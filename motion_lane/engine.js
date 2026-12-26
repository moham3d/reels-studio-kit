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

  function linear(t) {
    return clamp(t);
  }

  function resolveEasing(name) {
    if (name === 'easeOutExpo') return easeOutExpo;
    if (name === 'easeInOutCubic') return easeInOutCubic;
    if (name === 'linear') return linear;
    return easeOutCubic;
  }

  /**
   * Compute CSS transform for a plate/background layer from per-beat parallax config.
   */
  function computeParallaxTransform(cfg, progress) {
    if (!cfg || Number(cfg.strength) <= 0) return 'none';
    const p = clamp(progress);
    const strength = clamp(Number(cfg.strength) || 0, 0, 3);
    const dir = String(cfg.direction || 'dolly-pan').toLowerCase();
    const zoomBase = Math.max(1, Number(cfg.zoom) || 1.08);
    const fx = Array.isArray(cfg.focus) ? clamp(Number(cfg.focus[0]) || 0.5, 0, 1) : 0.5;
    const fy = Array.isArray(cfg.focus) ? clamp(Number(cfg.focus[1]) || 0.5, 0, 1) : 0.5;
    const shift = 42 * strength;
    let tx = 0;
    let ty = 0;
    let sc = 1 + (zoomBase - 1) * strength;
    if (dir === 'left') tx = lerp(shift * 0.5, -shift * 0.5, p);
    else if (dir === 'right') tx = lerp(-shift * 0.5, shift * 0.5, p);
    else if (dir === 'up') ty = lerp(shift * 0.5, -shift * 0.5, p);
    else if (dir === 'down') ty = lerp(-shift * 0.5, shift * 0.5, p);
    else if (dir === 'dolly-in') sc = lerp(1.0, zoomBase * (1 + 0.04 * strength), p);
    else if (dir === 'dolly-out') sc = lerp(zoomBase * (1 + 0.04 * strength), 1.0, p);
    else {
      // dolly-pan
      tx = lerp(-shift * 0.35, shift * 0.35, p);
      ty = lerp(shift * 0.15, -shift * 0.15, p);
      sc = lerp(1.0, zoomBase * (1 + 0.03 * strength), p);
    }
    const ox = (fx * 100).toFixed(2);
    const oy = (fy * 100).toFixed(2);
    return `transform-origin:${ox}% ${oy}%;transform:translate3d(${tx.toFixed(2)}px, ${ty.toFixed(2)}px, 0) scale(${sc.toFixed(4)});`;
  }

  /**
   * Compute CSS filter string for plate-only blur config.
   */
  function computeBlurRadius(cfg, localT) {
    if (!cfg) return 0;
    const target = Math.max(0, Number(cfg.radius) || 0);
    if (target <= 0) return 0;
    const animIn = Math.max(0, Number(cfg.animate_in) || 0);
    if (animIn <= 0.001) return target;
    return target * easeOutCubic(clamp(localT / animIn, 0, 1));
  }

  /**
   * Render a word-by-word RTL-safe caption bar without splitting Arabic letters.
   */
  function renderWordCaption(container, words, tSec, beat, dir) {
    if (!container) return;
    const bStart = Number(beat.start_sec) || 0;
    const bEnd = Number(beat.end_sec) || (bStart + 3.0);
    const beatWords = (Array.isArray(words) ? words : []).filter(
      (w) => w && Number(w.end) >= bStart - 0.05 && Number(w.start) <= bEnd + 0.05
    );
    let displayWords = beatWords;
    if (!displayWords.length) {
      // Fallback: evenly time beat.text words across the beat duration when ASR words aren't provided.
      const tokens = String(beat.text || '').trim().split(/\s+/).filter(Boolean);
      const span = Math.max(0.2, bEnd - bStart);
      displayWords = tokens.map((tok, idx) => ({
        text: tok,
        start: bStart + (span * idx) / tokens.length,
        end: bStart + (span * (idx + 1)) / tokens.length,
      }));
    }
    // Group into a clean window of up to 5 words around the active word.
    let activeIdx = displayWords.findIndex((w) => tSec >= Number(w.start) && tSec < Number(w.end));
    if (activeIdx === -1) {
      activeIdx = displayWords.findIndex((w) => Number(w.start) > tSec);
      if (activeIdx === -1) activeIdx = displayWords.length - 1;
      else if (activeIdx > 0) activeIdx -= 1;
    }
    const winStart = Math.max(0, activeIdx - 2);
    const winEnd = Math.min(displayWords.length, winStart + 5);
    const slice = displayWords.slice(winStart, winEnd);
    const html = slice
      .map((w, idx) => {
        const isActive = (winStart + idx) === activeIdx;
        const style = isActive
          ? 'background:#d4af37;color:#111;font-weight:900;padding:4px 12px;border-radius:10px;transform:scale(1.06);'
          : 'color:#fff;font-weight:700;padding:4px 8px;opacity:0.88;';
        return `<span class="word-cap-item${isActive ? ' active' : ''}" data-word-idx="${winStart + idx}" style="display:inline-block;margin:0 4px;transition:none;${style}">${escHtml(w.text)}</span>`;
      })
      .join(' ');
    container.setAttribute('dir', dir || 'rtl');
    container.innerHTML = `<div class="word-cap-line" style="display:flex;flex-wrap:wrap;justify-content:center;align-items:center;gap:4px;font-family:'Cairo','Tajawal',sans-serif;font-size:48px;line-height:1.45;text-shadow:0 3px 16px rgba(0,0,0,0.85);">${html}</div>`;
  }

  /**
   * Render full-line word-lit (karaoke) captions synced strictly to ASR word onsets.
   * - Full line visible in RTL order as whole-word spans (never per-letter).
   * - Active word (start <= t < end): gold #F5B301 + subtle scale/glow, opacity 1.
   * - Already-spoken words (t >= end): white #FFFFFF, opacity 1.
   * - Upcoming words (t < start): white #FFFFFF, opacity 0.55. NEVER lights before onset.
   * - Optional static English translation underneath (55% scale, ~50px min at 1080w, 85% opacity).
   */
  const _wordLitWarnedBeats = new Set();
  function renderWordLitCaption(container, words, tSec, beat, dir, stageWidth, stageHeight) {
    if (!container) return;
    const bStart = Number(beat.start_sec) || 0;
    const bEnd = Number(beat.end_sec) || (bStart + 3.0);
    const beatId = String(beat.id || `${bStart}-${bEnd}`);
    const wScale = (Number(stageWidth) || 1080) / 1080;

    // 1. Prefer pre-aligned/explicit beat.words (from verified script_text).
    //    NEVER display raw ASR text — ASR supplies timing ONLY.
    const explicitWords = Array.isArray(beat.words)
      ? beat.words.filter((w) => w && String(w.text || w.word || '').trim())
      : [];
    let displayWords = [];
    if (explicitWords.length) {
      displayWords = explicitWords.map((w) => ({
        text: String(w.text || w.word || '').trim(),
        start: Number(w.start),
        end: Number(w.end),
      }));
    } else {
      // Partition ASR words strictly by midpoint so boundary words never bleed across beats.
      const asrTimings = (Array.isArray(words) ? words : [])
        .filter((w) => {
          if (!w) return false;
          const ws = Number(w.start);
          const we = Number(w.end);
          const mid = (ws + we) * 0.5;
          return mid >= bStart && mid < bEnd;
        })
        .map((w) => ({ start: Number(w.start), end: Math.max(Number(w.start), Number(w.end)) }))
        .sort((a, b) => a.start - b.start || a.end - b.end);

      const scriptTokens = String(beat.text || '').trim().split(/\s+/).filter(Boolean);
      const m = scriptTokens.length;
      const n = asrTimings.length;
      if (!m) {
        if (!_wordLitWarnedBeats.has(beatId)) {
          _wordLitWarnedBeats.add(beatId);
          console.warn('WORD_LIT_NO_SCRIPT', `beat=${beatId} has empty beat.text; ASR display text is never used`);
        }
        displayWords = [];
      } else if (!n) {
        const span = Math.max(0.2, bEnd - bStart);
        if (!_wordLitWarnedBeats.has(beatId)) {
          _wordLitWarnedBeats.add(beatId);
          console.warn('WORD_LIT_NO_ASR', `beat=${beatId} missing ASR word timings; falling back to even division`);
        }
        displayWords = scriptTokens.map((tok, idx) => ({
          text: tok,
          start: bStart + (span * idx) / m,
          end: bStart + (span * (idx + 1)) / m,
        }));
      } else if (m === n) {
        displayWords = scriptTokens.map((tok, idx) => ({
          text: tok,
          start: asrTimings[idx].start,
          end: asrTimings[idx].end,
        }));
      } else {
        if (!_wordLitWarnedBeats.has(beatId)) {
          _wordLitWarnedBeats.add(beatId);
          console.warn('WORD_LIT_COUNT_MISMATCH', `beat=${beatId} script=${m} asr=${n}; sequence-aligned using verified script text`);
        }
        const boundaries = [asrTimings[0].start].concat(asrTimings.map((w) => w.end));
        const interp = (frac) => {
          const pos = clamp(frac, 0, 1) * n;
          const idx = Math.min(n - 1, Math.floor(pos));
          const rem = pos - idx;
          return boundaries[idx] + (boundaries[idx + 1] - boundaries[idx]) * rem;
        };
        displayWords = scriptTokens.map((tok, idx) => {
          const s0 = interp(idx / m);
          const s1 = Math.max(s0 + 0.02, interp((idx + 1) / m));
          return { text: tok, start: s0, end: s1 };
        });
      }
    }

    const arFontPx = Math.max(20, Math.round(91 * wScale));
    const enFontPx = Math.max(12, Math.round(50 * wScale)); // 50px at 1080w (~55% of 91px)
    const gapX = Math.max(6, Math.round(22 * wScale));
    const gapY = Math.max(6, Math.round(18 * wScale));
    const padX = Math.max(12, Math.round(64 * wScale));
    const lineGap = Math.max(10, Math.round(32 * wScale));

    // Safe zone: top 15% and bottom 25% clear; default bottom 36% keeps sub-line above
    // lower-third focal elements (silhouette heads, lanterns, rising sun disk ~1284px+).
    const hStage = Number(stageHeight) || 1920;
    const rawBottom = beat.caption_bottom != null ? Number(beat.caption_bottom) : NaN;
    const bottomFrac = Number.isFinite(rawBottom)
      ? (rawBottom > 1 ? rawBottom / hStage : rawBottom)
      : 0.36;
    const safeBottomFrac = clamp(bottomFrac, 0.25, 0.58);
    const bottomClearPx = Math.round(hStage * safeBottomFrac);
    const maxHeightPx = Math.round(hStage * Math.max(0.25, 0.85 - safeBottomFrac));
    container.style.left = `${padX}px`;
    container.style.right = `${padX}px`;
    container.style.top = 'auto';
    container.style.bottom = `${bottomClearPx}px`;
    container.style.maxHeight = `${maxHeightPx}px`;

    const spansHtml = displayWords
      .map((w, idx) => {
        const wStart = Number(w.start);
        const wEnd = Number(w.end);
        const isActive = tSec >= wStart && tSec < wEnd;
        const isSpoken = tSec >= wEnd;
        let cls = 'word-lit-item';
        let itemStyle = 'display:inline-block;transition:none;-webkit-text-stroke:0;';
        if (isActive) {
          cls += ' is-active';
          itemStyle += 'color:#F5B301;opacity:1;transform:scale(1.06);transform-origin:center;text-shadow:0 0 24px rgba(245,179,1,0.55),0 4px 18px rgba(0,0,0,0.85);';
        } else if (isSpoken) {
          cls += ' is-spoken';
          itemStyle += 'color:#FFFFFF;opacity:1;text-shadow:0 3px 16px rgba(0,0,0,0.82);';
        } else {
          cls += ' is-upcoming';
          itemStyle += 'color:#FFFFFF;opacity:0.55;text-shadow:0 3px 14px rgba(0,0,0,0.72);';
        }
        return `<span class="${cls}" data-word-idx="${idx}" data-start="${wStart.toFixed(3)}" data-end="${wEnd.toFixed(3)}" style="${itemStyle}">${escHtml(w.text)}</span>`;
      })
      .join(' ');

    const translationText = String(beat.translation || beat.subtitle || '').trim();
    const translationHtml = translationText
      ? `<div class="word-lit-translation" dir="ltr" style="margin-top:${lineGap}px;font-family:'Readex Pro','Archivo',sans-serif;font-size:${enFontPx}px;font-weight:500;line-height:1.3;color:#FFFFFF;opacity:0.85;text-align:center;-webkit-text-stroke:0;text-shadow:0 3px 14px rgba(0,0,0,0.8);">${escHtml(translationText)}</div>`
      : '';

    const textDir = dir || 'rtl';
    container.setAttribute('dir', textDir);
    container.innerHTML =
      `<div class="word-lit-wrap" style="display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;">` +
      `<div class="word-lit-line" dir="${textDir}" style="display:flex;flex-wrap:wrap;justify-content:center;align-items:center;column-gap:${gapX}px;row-gap:${gapY}px;font-family:'Cairo','Amiri','IBM Plex Sans Arabic',sans-serif;font-size:${arFontPx}px;font-weight:800;line-height:1.5;letter-spacing:0;-webkit-text-stroke:0;">${spansHtml}</div>` +
      translationHtml +
      `</div>`;
  }

  /**
   * First-class SVG draw-on beat renderer (kind='draw').
   * Progressively draws stroke via stroke-dashoffset, then fades in fill without jump,
   * and optionally pins an RTL-safe label at the path end.
   */
  function renderDrawOnBeat(container, beat, localT, bDur, ctx) {
    const props = beat.props || {};
    const drawDur = Math.max(0.05, Number(props.draw_duration) || 1.5);
    const easeFn = resolveEasing(props.easing || 'easeOutCubic');
    const drawProg = easeFn(clamp(localT / drawDur, 0, 1));
    const fillProg = clamp((localT - drawDur) / 0.35, 0, 1);
    const strokeColor = escHtml(props.stroke_color || '#d4af37');
    const strokeWidth = Number(props.stroke_width) || 6;
    const fillColor = escHtml(props.fill_color || '#d4af37');
    const fillOpacity = (props.fill_opacity != null ? Number(props.fill_opacity) : 0.25) * fillProg;
    const rawSvg = String(props.svg || '').trim();
    const viewBox = escHtml(props.viewBox || '0 0 1000 1000');

    let bodyMarkup = '';
    if (rawSvg.startsWith('/reel-assets/') || rawSvg.startsWith('http://') || rawSvg.startsWith('https://')) {
      bodyMarkup = `<img src="${escHtml(rawSvg)}" style="width:100%;height:100%;object-fit:contain;opacity:${Math.max(0.15, drawProg).toFixed(3)};" />`;
    } else if (rawSvg.toLowerCase().includes('<svg')) {
      bodyMarkup = rawSvg;
    } else if (rawSvg.toLowerCase().includes('<path')) {
      bodyMarkup = `<svg class="ml-draw-svg" viewBox="${viewBox}" width="100%" height="100%">${rawSvg}</svg>`;
    } else {
      bodyMarkup = `<svg class="ml-draw-svg" viewBox="${viewBox}" width="100%" height="100%"><path d="${escHtml(rawSvg)}" /></svg>`;
    }

    const labelText = props.label ? String(props.label).trim() : '';
    const dir = (ctx && ctx.dir) || 'rtl';

    container.innerHTML = `
      <div class="ml-draw-beat" style="position:absolute;inset:0;background:radial-gradient(circle at 50% 45%,#1f2329 0%,#0b0d10 100%);display:flex;align-items:center;justify-content:center;overflow:hidden;">
        <div class="ml-draw-canvas" style="position:relative;width:86%;height:68%;display:flex;align-items:center;justify-content:center;">
          ${bodyMarkup}
          ${labelText ? `<div class="ml-draw-label" dir="${dir}" style="position:absolute;padding:10px 20px;border-radius:12px;background:rgba(15,17,22,0.88);border:2px solid ${strokeColor};color:#fff;font-family:'Cairo','Tajawal',sans-serif;font-size:38px;font-weight:800;white-space:nowrap;opacity:${clamp((drawProg - 0.85) / 0.15, 0, 1).toFixed(3)};">${escHtml(labelText)}</div>` : ''}
        </div>
      </div>
    `;

    const svgEl = container.querySelector('svg');
    if (svgEl) {
      svgEl.style.width = '100%';
      svgEl.style.height = '100%';
      const shapes = svgEl.querySelectorAll('path, polyline, polygon, circle, ellipse, rect, line');
      let lastEndPt = null;
      let vbW = 1000;
      let vbH = 1000;
      const vbAttr = svgEl.getAttribute('viewBox');
      if (vbAttr) {
        const vbParts = vbAttr.trim().split(/[\s,]+/).map(Number);
        if (vbParts.length === 4 && vbParts[2] > 0 && vbParts[3] > 0) {
          vbW = vbParts[2];
          vbH = vbParts[3];
        }
      }
      shapes.forEach((el) => {
        let totalLen = 1000;
        try {
          if (typeof el.getTotalLength === 'function') {
            totalLen = Math.max(1, el.getTotalLength());
            if (typeof el.getPointAtLength === 'function') {
              lastEndPt = el.getPointAtLength(totalLen);
            }
          }
        } catch (e) {
          totalLen = 1000;
        }
        el.setAttribute('fill', fillColor);
        el.setAttribute('fill-opacity', fillOpacity.toFixed(4));
        el.setAttribute('stroke', strokeColor);
        el.setAttribute('stroke-width', String(strokeWidth));
        el.setAttribute('stroke-linecap', 'round');
        el.setAttribute('stroke-linejoin', 'round');
        el.setAttribute('stroke-dasharray', String(totalLen));
        el.setAttribute('stroke-dashoffset', String((totalLen * (1 - drawProg)).toFixed(2)));
      });
      const lbl = container.querySelector('.ml-draw-label');
      if (lbl && lastEndPt) {
        const lx = clamp((lastEndPt.x / vbW) * 100, 12, 88);
        const ly = clamp((lastEndPt.y / vbH) * 100, 12, 88);
        lbl.style.left = `${lx.toFixed(2)}%`;
        lbl.style.top = `${ly.toFixed(2)}%`;
        lbl.style.transform = 'translate(-50%, -120%)';
      }
    }
  }

  window.MotionLane = {
    clamp,
    lerp,
    linear,
    easeOutExpo,
    easeOutCubic,
    easeInOutCubic,
    resolveEasing,
    springPop,
    escHtml,
    formatHeadline,
    clipRevealStyle,
    renderPropVisual,
    computeParallaxTransform,
    computeBlurRadius,
    renderWordCaption,
    renderDrawOnBeat,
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
    const injectedAssetCss = [];
    for (const [tid, tdef] of Object.entries(customMap)) {
      if (tdef && typeof tdef.render_js === 'string') {
        const assets = (tdef.assets && typeof tdef.assets === 'object') ? tdef.assets : {};
        for (const [aname, acontent] of Object.entries(assets)) {
          if (typeof acontent !== 'string') continue;
          const lower = String(aname).toLowerCase();
          if (lower.endsWith('.css')) {
            injectedAssetCss.push(acontent);
          } else if (lower.endsWith('.js')) {
            // Skip re-executing vendored GSAP if global gsap is already loaded
            if (lower === 'gsap.min.js' && window.gsap && window.gsap.version) continue;
            try {
              (new Function(acontent))();
            } catch (err) {
              console.warn(`Custom template '${tid}' asset '${aname}' failed:`, err.message);
            }
          }
        }
        try {
          customFns[tid] = {
            css: String(tdef.css || ''),
            assets,
            fn: new Function('stage', 'beat', 'localT', 'bDur', 'ctx', 'ML', tdef.render_js),
          };
        } catch (err) {
          throw new Error(`Invalid custom template '${tid}' JS: ${err.message}`);
        }
      }
    }

    const styleName = String(currentPlan.style || 'editorial-cutout').toLowerCase();
    const beats = Array.isArray(currentPlan.beats) ? currentPlan.beats : [];
    const asrWords = Array.isArray(currentPlan._asr_words) ? currentPlan._asr_words : [];
    stage.innerHTML = '';

    // Dedicated plate/backdrop layer (receives parallax & blur ONLY — never captions/logo)
    const contentLayer = document.createElement('div');
    contentLayer.id = 'ml-content-layer';
    contentLayer.style.cssText = 'position:absolute;inset:0;overflow:hidden;';
    stage.appendChild(contentLayer);

    // Separate sharp overlay layer for draw-on beats, word captions, and optional blur-safe text
    const fxLayer = document.createElement('div');
    fxLayer.id = 'ml-fx-layer';
    fxLayer.style.cssText = 'position:absolute;inset:0;pointer-events:none;z-index:20;';
    stage.appendChild(fxLayer);

    const wordCapLayer = document.createElement('div');
    wordCapLayer.id = 'ml-word-caption-layer';
    wordCapLayer.style.cssText = 'position:absolute;left:60px;right:60px;bottom:170px;pointer-events:none;z-index:40;';
    stage.appendChild(wordCapLayer);

    let baseRenderer = null;
    if (styleName === 'custom') {
      const styleEl = document.createElement('style');
      styleEl.textContent = injectedAssetCss.concat(Object.values(customFns).map((c) => c.css)).join('\n');
      contentLayer.appendChild(styleEl);
      const layer = document.createElement('div');
      layer.style.cssText = 'position:absolute;inset:0;overflow:hidden;';
      contentLayer.appendChild(layer);
      baseRenderer = {
        render(t) {
          let beat = null;
          for (let i = 0; i < beats.length; i++) {
            const s0 = Number(beats[i].start_sec) || 0;
            const s1 = Number(beats[i].end_sec) || (s0 + 3.0);
            if (t >= s0 && t < s1) { beat = beats[i]; break; }
          }
          if (!beat) { layer.innerHTML = ''; return; }
          if (String(beat.kind || '').toLowerCase() === 'draw') { layer.innerHTML = ''; return; }
          const entry = customFns[String(beat.template || '').toLowerCase()];
          if (!entry) {
            throw new Error(`Custom motion template not found: ${beat.template}`);
          }
          const bStart = Number(beat.start_sec) || 0;
          const bEnd = Number(beat.end_sec) || (bStart + 3.0);
          entry.fn(
            layer,
            beat,
            Math.max(0, t - bStart),
            Math.max(0.2, bEnd - bStart),
            { width, height, lang, dir, assets: entry.assets || {}, gsap: window.gsap || null },
            window.MotionLane
          );
        },
      };
    } else {
      const factory = STYLES[styleName];
      if (!factory) {
        throw new Error(`Unknown motion_lane style: ${styleName}. Available: ${Object.keys(STYLES).join(', ')}, custom`);
      }
      baseRenderer = factory(contentLayer, currentPlan, { width, height, lang, dir, customFns });
    }

    currentRenderer = {
      render(t) {
        let activeBeat = null;
        for (let i = 0; i < beats.length; i++) {
          const s0 = Number(beats[i].start_sec) || 0;
          const s1 = Number(beats[i].end_sec) || (s0 + 3.0);
          if (t >= s0 && t < s1) { activeBeat = beats[i]; break; }
        }
        const bStart = activeBeat ? (Number(activeBeat.start_sec) || 0) : 0;
        const bEnd = activeBeat ? (Number(activeBeat.end_sec) || (bStart + 3.0)) : 3.0;
        const bDur = Math.max(0.2, bEnd - bStart);
        const localT = Math.max(0, t - bStart);
        const prog = clamp(localT / bDur, 0, 1);

        // Render base style layer (unless beat is a standalone kind='draw')
        if (activeBeat && String(activeBeat.kind || '').toLowerCase() === 'draw') {
          contentLayer.style.visibility = 'hidden';
          fxLayer.style.display = 'block';
          renderDrawOnBeat(fxLayer, activeBeat, localT, bDur, { width, height, lang, dir });
        } else {
          contentLayer.style.visibility = 'visible';
          fxLayer.style.display = 'none';
          fxLayer.innerHTML = '';
          baseRenderer.render(t);
        }

        // Apply per-beat parallax transform to contentLayer only
        if (activeBeat && activeBeat.parallax && Number(activeBeat.parallax.strength) > 0) {
          const pt = computeParallaxTransform(activeBeat.parallax, prog);
          const oxMatch = pt.match(/transform-origin:([^;]+);/);
          const trMatch = pt.match(/transform:([^;]+);/);
          contentLayer.style.transformOrigin = oxMatch ? oxMatch[1] : '50% 50%';
          contentLayer.style.transform = trMatch ? trMatch[1] : 'none';
        } else {
          contentLayer.style.transform = 'none';
        }

        // Apply per-beat blur strictly to plate/contentLayer only (never captions/logo)
        if (activeBeat && activeBeat.blur) {
          const rad = computeBlurRadius(activeBeat.blur, localT);
          contentLayer.style.filter = rad > 0.01 ? `blur(${rad.toFixed(2)}px)` : 'none';
        } else {
          contentLayer.style.filter = 'none';
        }

        // Render word-mode / word-lit RTL captions on separate sharp layer when enabled
        const capMode = activeBeat ? String(activeBeat.caption_mode || currentPlan.caption_mode || 'phrase').toLowerCase() : 'phrase';
        if (activeBeat && capMode === 'word_lit') {
          wordCapLayer.style.display = 'block';
          renderWordLitCaption(wordCapLayer, asrWords, t, activeBeat, dir, width, height);
        } else if (activeBeat && capMode === 'word') {
          wordCapLayer.style.left = '60px';
          wordCapLayer.style.right = '60px';
          wordCapLayer.style.bottom = '170px';
          wordCapLayer.style.maxHeight = 'none';
          wordCapLayer.style.display = 'block';
          renderWordCaption(wordCapLayer, asrWords, t, activeBeat, dir);
        } else {
          wordCapLayer.style.display = 'none';
          wordCapLayer.innerHTML = '';
        }
      },
    };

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
