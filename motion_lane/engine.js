/* Reels Studio Motion Lane — Deterministic pure-function-of-time engine */
(function () {
  const STYLES = {};

  function clamp(v, lo = 0, hi = 1) {
    return Math.max(lo, Math.min(hi, v));
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function easeOutExpo(t) {
    t = clamp(t);
    return t >= 1 ? 1 : 1 - Math.pow(2, -10 * t);
  }

  function easeOutCubic(t) {
    t = clamp(t);
    return 1 - Math.pow(1 - t, 3);
  }

  function easeInOutCubic(t) {
    t = clamp(t);
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  }

  function springPop(t) {
    t = clamp(t);
    if (t === 0 || t === 1) return t;
    const c1 = 1.70158;
    const c3 = c1 + 1;
    return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
  }

  function escHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  /**
   * Highlight a single accent phrase inside a headline without breaking Arabic joining.
   * Always operates on whole words / phrase runs, never per-letter spans.
   */
  function formatHeadline(text, accentWord, accentClass) {
    const raw = String(text || '').trim();
    if (!raw) return '';
    const accent = String(accentWord || '').trim();
    if (!accent) return escHtml(raw).replace(/\n/g, '<br/>');
    const idx = raw.toLowerCase().indexOf(accent.toLowerCase());
    if (idx === -1) return escHtml(raw).replace(/\n/g, '<br/>');
    const before = raw.slice(0, idx);
    const match = raw.slice(idx, idx + accent.length);
    const after = raw.slice(idx + accent.length);
    return (
      escHtml(before).replace(/\n/g, '<br/>') +
      `<span class="${accentClass}">${escHtml(match)}</span>` +
      escHtml(after).replace(/\n/g, '<br/>')
    );
  }

  /**
   * Stepped clip-path wipe for typewriter reveal (RTL-safe: clips from left to right when dir=rtl).
   */
  function clipRevealStyle(progress, isRtl) {
    const p = clamp(progress);
    const steps = 14;
    const stepped = p >= 0.99 ? 1 : Math.floor(p * steps) / steps;
    const hidePct = ((1 - stepped) * 100).toFixed(2);
    if (isRtl) {
      return `clip-path: inset(0 0 0 ${hidePct}%);`;
    }
    return `clip-path: inset(0 ${hidePct}% 0 0);`;
  }

  /**
   * Resolve an image/vector prop URL (supports /reel-assets/, /vectors/, data:, http:, or procedural placeholder).
   */
  function renderPropVisual(prop, fallbackKind, theme) {
    const src = prop && (prop.image_url || prop.url || prop.vector_url);
    if (src) {
      const cls = prop.halftone ? 'prop-img prop-halftone' : 'prop-img';
      return `<img class="${cls}" src="${escHtml(src)}" alt="" />`;
    }
    const kind = (prop && prop.kind) || fallbackKind || 'portrait';
    const accent = (theme && theme.accent) || '#c4121f';
    const ink = (theme && theme.ink) || '#2a241f';
    const bg = (theme && theme.bg) || '#221d19';

    if (kind === 'map') {
      return `<svg viewBox="0 0 320 220" width="100%" height="100%" preserveAspectRatio="xMidYMid slice">
        <rect width="320" height="220" fill="${bg}"/>
        <g stroke="${ink}" stroke-opacity="0.35" stroke-width="1.2" fill="none">
          <path d="M0 40 H320 M0 90 H320 M0 140 H320 M0 190 H320"/>
          <path d="M55 0 V220 M120 0 V220 M185 0 V220 M250 0 V220"/>
        </g>
        <path d="M24 180 C85 150, 110 80, 175 95 C220 105, 255 55, 295 45" stroke="${accent}" stroke-width="3.2" stroke-dasharray="7 6" fill="none"/>
        <circle cx="84" cy="144" r="6" fill="${accent}"/>
        <circle cx="175" cy="95" r="8" fill="${accent}"/>
        <circle cx="295" cy="45" r="7" fill="${accent}"/>
        <circle cx="175" cy="95" r="22" stroke="${accent}" stroke-width="2" fill="none" opacity="0.45"/>
      </svg>`;
    }
    if (kind === 'keyboard') {
      return `<svg viewBox="0 0 360 150" width="100%" height="100%">
        <rect x="8" y="10" width="344" height="130" rx="16" fill="#23252a" stroke="#3c4048" stroke-width="2"/>
        ${Array.from({ length: 4 }, (_, r) =>
          Array.from({ length: 11 }, (_, c) => {
            const w = (r === 3 && c >= 3 && c <= 7) ? 0 : 25;
            if (!w) return '';
            const x = 22 + c * 29;
            const y = 24 + r * 28;
            const hi = (r === 1 && c === 4) ? accent : '#343840';
            return `<rect x="${x}" y="${y}" width="${w}" height="22" rx="4" fill="${hi}" stroke="#4a4f5a" stroke-width="1"/>`;
          }).join('')
        ).join('')}
        <rect x="109" y="108" width="142" height="22" rx="4" fill="#343840" stroke="#4a4f5a" stroke-width="1"/>
      </svg>`;
    }
    if (kind === 'bills') {
      return `<svg viewBox="0 0 260 150" width="100%" height="100%">
        <g transform="rotate(-10 130 75)">
          <rect x="26" y="34" width="208" height="86" rx="8" fill="#c9d3c2" stroke="#536350" stroke-width="2"/>
          <rect x="36" y="44" width="188" height="66" rx="4" fill="none" stroke="#536350" stroke-width="1.5" stroke-dasharray="4 3"/>
          <circle cx="130" cy="77" r="22" fill="#aebba6" stroke="#536350" stroke-width="1.5"/>
          <text x="130" y="84" text-anchor="middle" font-family="Archivo, sans-serif" font-size="22" font-weight="800" fill="#2f3b2e">$100</text>
        </g>
      </svg>`;
    }
    if (kind === 'lantern') {
      return `<svg viewBox="0 0 180 260" width="100%" height="100%">
        <defs>
          <radialGradient id="lglow" cx="50%" cy="56%" r="48%">
            <stop offset="0%" stop-color="#f5e67b" stop-opacity="0.95"/>
            <stop offset="45%" stop-color="#c8b94e" stop-opacity="0.45"/>
            <stop offset="100%" stop-color="#c8b94e" stop-opacity="0"/>
          </radialGradient>
        </defs>
        <circle cx="90" cy="148" r="82" fill="url(#lglow)"/>
        <path d="M68 58 H112 L124 88 H56 Z" fill="#232528"/>
        <rect x="58" y="88" width="64" height="106" rx="10" fill="#1e2022" fill-opacity="0.82" stroke="#3a3d42" stroke-width="3"/>
        <ellipse cx="90" cy="146" rx="18" ry="26" fill="#fff6b3"/>
        <rect x="50" y="194" width="80" height="16" rx="5" fill="#232528"/>
      </svg>`;
    }
    if (kind === 'document' || kind === 'report') {
      return `<svg viewBox="0 0 240 280" width="100%" height="100%">
        <rect width="240" height="280" fill="#b4a69a"/>
        <rect x="20" y="24" width="110" height="14" rx="2" fill="#3a2f29" opacity="0.75"/>
        <rect x="20" y="54" width="200" height="8" rx="2" fill="#3a2f29" opacity="0.45"/>
        <rect x="20" y="72" width="175" height="8" rx="2" fill="#3a2f29" opacity="0.45"/>
        <rect x="20" y="90" width="190" height="8" rx="2" fill="#3a2f29" opacity="0.45"/>
        <rect x="20" y="120" width="200" height="82" rx="4" fill="#8b7d72" opacity="0.4"/>
        <rect x="20" y="220" width="140" height="10" rx="2" fill="#3a2f29" opacity="0.5"/>
        <rect x="130" y="18" width="90" height="28" rx="4" fill="none" stroke="${accent}" stroke-width="3" transform="rotate(8 175 32)"/>
        <text x="175" y="37" text-anchor="middle" font-family="Archivo, sans-serif" font-size="13" font-weight="800" fill="${accent}" transform="rotate(8 175 32)">CASE FILE</text>
      </svg>`;
    }
    // Default: atmospheric portrait / silhouette
    return `<svg viewBox="0 0 240 280" width="100%" height="100%" preserveAspectRatio="xMidYMid slice">
      <defs>
        <radialGradient id="pg" cx="50%" cy="35%" r="65%">
          <stop offset="0%" stop-color="#5a4f46"/>
          <stop offset="100%" stop-color="#1c1815"/>
        </radialGradient>
      </defs>
      <rect width="240" height="280" fill="url(#pg)"/>
      <circle cx="120" cy="100" r="42" fill="#2c2622" stroke="#8c7d70" stroke-opacity="0.35" stroke-width="2"/>
      <path d="M46 270 C52 192, 82 162, 120 162 C158 162, 188 192, 194 270 Z" fill="#241f1c" stroke="#8c7d70" stroke-opacity="0.3" stroke-width="2"/>
    </svg>`;
  }

  let currentPlan = null;
  let currentRenderer = null;

  window.MotionLane = {
    clamp,
    lerp,
    easeOutExpo,
    easeOutCubic,
    easeInOutCubic,
    springPop,
    escHtml,
    formatHeadline,
    clipRevealStyle,
    renderPropVisual,
    registerStyle(name, factory) {
      STYLES[name] = factory;
    },
    getRegisteredStyles() {
      return Object.keys(STYLES);
    },
  };

  window.__initMotionPlan = async function (plan) {
    currentPlan = plan || {};
    const stage = document.getElementById('stage');
    const width = Number(currentPlan.width) || 1080;
    const height = Number(currentPlan.height) || 1920;
    const lang = String(currentPlan.lang || 'ar').toLowerCase();
    const dir = currentPlan.dir || (lang.startsWith('ar') ? 'rtl' : 'ltr');

    stage.style.width = `${width}px`;
    stage.style.height = `${height}px`;
    stage.setAttribute('dir', dir);
    stage.setAttribute('lang', lang);

    // Fit stage cleanly to current viewport (supports --scale 0.5 previews)
    const vw = window.innerWidth || width;
    const vh = window.innerHeight || height;
    const scale = Math.min(vw / width, vh / height);
    stage.style.transform = `scale(${scale})`;

    // Register any agent-submitted custom templates injected on the plan
    const customMap = currentPlan._custom_templates || {};
    const customFns = {};
    for (const [tid, tdef] of Object.entries(customMap)) {
      if (tdef && typeof tdef.render_js === 'string') {
        try {
          customFns[tid] = {
            css: String(tdef.css || ''),
            fn: new Function('stage', 'beat', 'localT', 'bDur', 'ctx', 'ML', tdef.render_js),
          };
        } catch (err) {
          throw new Error(`Invalid custom template '${tid}' JS: ${err.message}`);
        }
      }
    }

    const styleName = String(currentPlan.style || 'editorial-cutout').toLowerCase();
    stage.innerHTML = '';

    if (styleName === 'custom') {
      const beats = Array.isArray(currentPlan.beats) ? currentPlan.beats : [];
      const styleEl = document.createElement('style');
      styleEl.textContent = Object.values(customFns).map((c) => c.css).join('\n');
      stage.appendChild(styleEl);
      const layer = document.createElement('div');
      layer.style.cssText = 'position:absolute;inset:0;overflow:hidden;';
      stage.appendChild(layer);
      currentRenderer = {
        render(t) {
          let beat = null;
          for (let i = 0; i < beats.length; i++) {
            const s0 = Number(beats[i].start_sec) || 0;
            const s1 = Number(beats[i].end_sec) || (s0 + 3.0);
            if (t >= s0 && t < s1) { beat = beats[i]; break; }
          }
          if (!beat) { layer.innerHTML = ''; return; }
          const entry = customFns[String(beat.template || '').toLowerCase()];
          if (!entry) {
            throw new Error(`Custom motion template not found: ${beat.template}`);
          }
          const bStart = Number(beat.start_sec) || 0;
          const bEnd = Number(beat.end_sec) || (bStart + 3.0);
          entry.fn(layer, beat, Math.max(0, t - bStart), Math.max(0.2, bEnd - bStart), { width, height, lang, dir }, window.MotionLane);
        },
      };
    } else {
      const factory = STYLES[styleName];
      if (!factory) {
        throw new Error(`Unknown motion_lane style: ${styleName}. Available: ${Object.keys(STYLES).join(', ')}, custom`);
      }
      currentRenderer = factory(stage, currentPlan, { width, height, lang, dir, customFns });
    }

    if (document.fonts && document.fonts.ready) {
      await document.fonts.ready;
    }
    return { ok: true, style: styleName, beats: (currentPlan.beats || []).length };
  };

  window.__seekTime = function (tSec) {
    if (!currentRenderer) return;
    currentRenderer.render(Math.max(0, Number(tSec) || 0));
  };

  window.__seekFrame = function (frameIdx) {
    if (!currentPlan || !currentRenderer) return;
    const fps = Number(currentPlan.fps) || 30;
    const tSec = Math.max(0, Number(frameIdx) || 0) / fps;
    currentRenderer.render(tSec);
  };
})();
