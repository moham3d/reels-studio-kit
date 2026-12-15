/* Style 4: editorial-cutout — Pinterest Pins 2 & 3 Fusion
 * Dark/Light polarity flips, dotted/square editorial grid, halftone & taped cutouts,
 * diagonal architectural hairlines, directional cast shadows, and single crimson accent word.
 */
(function () {
  const ML = window.MotionLane;

  ML.registerStyle('editorial-cutout', function (stage, plan, ctx) {
    const isRtl = ctx.dir === 'rtl';
    const fontMain = isRtl ? "'Cairo', 'Readex Pro', sans-serif" : "'Archivo', sans-serif";
    const fontSerif = isRtl ? "'Amiri', serif" : "Georgia, serif";

    const beats = Array.isArray(plan.beats) && plan.beats.length ? plan.beats : [
      { id: 'b1', start_sec: 0, end_sec: 2.5, template: 'halftone-hook', text: 'But your growth?', accent_word: 'growth', subtitle: 'still stuck', tone: 'dark' },
    ];

    stage.innerHTML = `
      <style>
        .ec-root { position:absolute; inset:0; overflow:hidden; font-family:${fontMain}; }
        .ec-bg-dark {
          background:#08080a; color:#f7f7f7;
        }
        .ec-bg-light-dots {
          background-color:#f5f3ee; color:#19191b;
          background-image:radial-gradient(rgba(25,25,28,0.16) 1.5px, transparent 1.5px);
          background-size:34px 34px;
        }
        .ec-bg-light-grid {
          background-color:#ecece7; color:#1d1d1f;
          background-image:
            linear-gradient(to right, rgba(30,30,34,0.08) 1px, transparent 1px),
            linear-gradient(to bottom, rgba(30,30,34,0.08) 1px, transparent 1px);
          background-size:56px 56px;
        }
        .ec-layer {
          position:absolute; inset:0; display:flex; flex-direction:column;
          align-items:center; justify-content:center; padding:170px 88px 250px;
        }
        .ec-headline {
          font-size:82px; font-weight:800; line-height:1.15; text-align:center;
          max-width:900px; z-index:4;
        }
        .ec-headline-glow {
          text-shadow:0 0 22px rgba(255,255,255,0.42), 0 0 56px rgba(255,255,255,0.16);
        }
        .ec-crimson { color:#e63946; }
        .ec-sub-blur {
          font-size:44px; font-weight:600; opacity:0.65; margin-top:24px;
          filter:blur(1.4px); z-index:4; text-align:center;
        }
        .ec-sub {
          font-size:36px; font-weight:600; opacity:0.72; margin-top:18px;
          z-index:4; text-align:center;
        }
        .ec-badges {
          position:absolute; top:146px; left:88px; right:88px;
          display:flex; justify-content:space-between; align-items:center; z-index:5;
        }
        .ec-badge {
          padding:6px 14px; border-radius:6px; font-family:'Archivo',sans-serif;
          font-size:20px; font-weight:700; border:1.5px solid currentColor; opacity:0.55;
        }
        .ec-halftone-wrap {
          position:relative; width:460px; height:480px; margin-bottom:28px;
          display:flex; align-items:center; justify-content:center;
        }
        .ec-halftone-img {
          width:100%; height:100%; border-radius:28px; overflow:hidden;
          filter:grayscale(1) contrast(1.45) brightness(0.88);
          box-shadow:0 30px 70px rgba(0,0,0,0.8);
        }
        .ec-halftone-img .prop-img { width:100%; height:100%; object-fit:cover; }
        .ec-glow-orb {
          position:absolute; top:22px; width:260px; height:260px; border-radius:50%;
          background:radial-gradient(circle, rgba(255,255,255,0.96) 0%, rgba(255,255,255,0.82) 55%, rgba(255,255,255,0) 76%);
          box-shadow:0 0 70px rgba(255,255,255,0.55);
          display:flex; align-items:center; justify-content:center; text-align:center;
          padding:24px; color:#111; font-size:38px; font-weight:800; line-height:1.15;
        }
        .ec-taped-card {
          position:relative; width:760px; padding:26px; background:#ffffff;
          border-radius:14px; box-shadow:0 34px 64px rgba(18,18,22,0.22);
          margin-top:42px; z-index:3;
        }
        .ec-tape {
          position:absolute; width:170px; height:44px;
          background:rgba(232,222,196,0.78);
          border:1px solid rgba(165,152,124,0.35);
          box-shadow:0 6px 14px rgba(0,0,0,0.12);
          z-index:6;
        }
        .ec-tape-tl { top:-18px; left:-36px; transform:rotate(-28deg); }
        .ec-tape-br { bottom:-16px; right:-34px; transform:rotate(-24deg); }
        .ec-cutout-visual { width:100%; height:340px; border-radius:8px; overflow:hidden; background:#1e2024; }
        .ec-cutout-visual .prop-img { width:100%; height:100%; object-fit:cover; }
        .ec-diag-lines { position:absolute; inset:0; width:1080px; height:1920px; pointer-events:none; z-index:1; }
        .ec-corner-prop {
          position:absolute; width:420px; height:260px; z-index:2;
          filter:drop-shadow(0 30px 38px rgba(20,22,18,0.28));
        }
        .ec-big-num {
          font-family:${fontSerif}; font-size:150px; font-weight:800; line-height:1;
          color:#1c1c1e; margin-top:16px; z-index:4;
        }
        .ec-pushpin-card {
          position:relative; width:720px; padding:48px 44px; border-radius:18px;
          background:#e0ded8; color:#19191b; text-align:center;
          box-shadow:0 32px 60px rgba(0,0,0,0.2); z-index:4;
        }
        .ec-red-pin {
          position:absolute; top:-20px; left:50%; transform:translateX(-50%);
          width:36px; height:36px; border-radius:50%;
          background:radial-gradient(circle at 35% 30%, #ff5a66, #c91827 72%);
          box-shadow:0 12px 20px rgba(0,0,0,0.35);
        }
      </style>
      <div class="ec-root" id="ec-root"></div>
    `;

    const root = stage.querySelector('#ec-root');

    return {
      render(t) {
        let beat = null;
        for (let i = 0; i < beats.length; i++) {
          const s0 = Number(beats[i].start_sec) || 0;
          const s1 = Number(beats[i].end_sec) || (s0 + 2.4);
          if (t >= s0 && t < s1) { beat = beats[i]; break; }
        }
        if (!beat) {
          root.innerHTML = '';
          return;
        }

        const bStart = Number(beat.start_sec) || 0;
        const bEnd = Number(beat.end_sec) || (bStart + 2.4);
        const bDur = Math.max(0.4, bEnd - bStart);
        const localT = t - bStart;

        const tpl = String(beat.template || 'taped-cutout').toLowerCase();
        const props = beat.props || {};
        const defaultTone = tpl === 'halftone-hook' ? 'dark' : 'light';
        const isDark = String(beat.tone || defaultTone).toLowerCase() === 'dark';

        root.className = 'ec-root ' + (
          isDark ? 'ec-bg-dark' : (tpl === 'diagonal-frame' ? 'ec-bg-light-grid' : 'ec-bg-light-dots')
        );

        const pIn = ML.easeOutExpo(ML.clamp(localT / Math.min(0.42, bDur * 0.36)));
        const pOut = localT > bDur - 0.16 ? ML.clamp((bDur - localT) / 0.16) : 1;
        const vis = Math.min(pIn, pOut);
        const ty = (1 - pIn) * 34;

        const headHtml = `<div class="ec-headline ${isDark ? 'ec-headline-glow' : ''}">${ML.formatHeadline(beat.text || '', beat.accent_word || '', 'ec-crimson')}</div>`;

        if (tpl === 'halftone-hook') {
          const visual = ML.renderPropVisual(props, 'portrait', { accent: '#e63946', ink: '#d4d4d8', bg: '#16161a' });
          root.innerHTML = `
            <div class="ec-layer" style="opacity:${vis.toFixed(3)};transform:translateY(${ty.toFixed(1)}px);">
              <div class="ec-halftone-wrap">
                <div class="ec-halftone-img">${visual}</div>
                <div class="ec-glow-orb">${ML.formatHeadline(beat.text || '', beat.accent_word || '', 'ec-crimson')}</div>
              </div>
              ${beat.subtitle ? `<div class="ec-sub-blur">${ML.escHtml(beat.subtitle)}</div>` : ''}
            </div>`;
        } else if (tpl === 'curve-band') {
          const dash = (1500 * (1 - pIn)).toFixed(1);
          root.innerHTML = `
            <svg class="ec-diag-lines" viewBox="0 0 1080 1920">
              <path d="M -80 1280 C 260 1160, 390 660, 740 620 C 920 600, 1020 500, 1160 440"
                fill="none" stroke="rgba(130,130,136,0.28)" stroke-width="110" stroke-linecap="round"
                stroke-dasharray="1500" stroke-dashoffset="${dash}"/>
            </svg>
            <div class="ec-layer" style="opacity:${vis.toFixed(3)};transform:translateY(${ty.toFixed(1)}px);">
              ${headHtml}
              ${beat.subtitle ? `<div class="ec-sub">${ML.escHtml(beat.subtitle)}</div>` : ''}
            </div>`;
        } else if (tpl === 'diagonal-frame') {
          const slide = (1 - pIn) * 140;
          const propA = ML.renderPropVisual(props.top_prop || props, props.kind || 'bills', { accent: '#c8b94e', ink: '#333', bg: '#dcdcd6' });
          const propB = ML.renderPropVisual(props.bottom_prop || { kind: props.bottom_kind || 'lantern' }, 'lantern', { accent: '#c8b94e', ink: '#333', bg: '#dcdcd6' });
          root.innerHTML = `
            <svg class="ec-diag-lines" viewBox="0 0 1080 1920">
              <line x1="0" y1="360" x2="1080" y2="1440" stroke="rgba(30,30,34,0.14)" stroke-width="1.5"/>
              <line x1="1080" y1="320" x2="0" y2="1400" stroke="rgba(30,30,34,0.14)" stroke-width="1.5"/>
            </svg>
            <div class="ec-corner-prop" style="top:190px;right:${(-40 - slide).toFixed(1)}px;opacity:${vis.toFixed(3)};">${propA}</div>
            <div class="ec-corner-prop" style="bottom:270px;left:${(-30 - slide).toFixed(1)}px;opacity:${vis.toFixed(3)};">${propB}</div>
            <div class="ec-layer" style="opacity:${vis.toFixed(3)};transform:translateY(${(ty * 0.6).toFixed(1)}px);">
              ${headHtml}
              ${props.number != null ? `<div class="ec-big-num">${ML.escHtml(props.number)}</div>` : ''}
              ${beat.subtitle ? `<div class="ec-sub">${ML.escHtml(beat.subtitle)}</div>` : ''}
            </div>`;
        } else if (tpl === 'pushpin-card') {
          root.innerHTML = `
            <svg class="ec-diag-lines" viewBox="0 0 1080 1920">
              <path d="M 140 1540 C 320 1320, 420 1120, 540 960" stroke="#e63946" stroke-width="3.5" stroke-dasharray="10 8" fill="none" opacity="0.7"/>
            </svg>
            <div class="ec-layer" style="opacity:${vis.toFixed(3)};transform:translateY(${ty.toFixed(1)}px);">
              <div class="ec-pushpin-card" style="transform:rotate(${(props.rotate != null ? props.rotate : -2)}deg);">
                <div class="ec-red-pin"></div>
                ${headHtml}
                ${beat.subtitle ? `<div class="ec-sub">${ML.escHtml(beat.subtitle)}</div>` : ''}
              </div>
            </div>`;
        } else {
          // Default: taped-cutout
          const visual = ML.renderPropVisual(props, props.kind || 'keyboard', { accent: '#e63946', ink: '#222', bg: '#202227' });
          root.innerHTML = `
            <div class="ec-badges">
              <span class="ec-badge">${ML.escHtml(props.badge_left || 'HD')}</span>
              <span class="ec-badge">${ML.escHtml(props.badge_right || '4K')}</span>
            </div>
            <div class="ec-layer" style="opacity:${vis.toFixed(3)};transform:translateY(${ty.toFixed(1)}px);">
              ${headHtml}
              ${beat.subtitle ? `<div class="ec-sub">${ML.escHtml(beat.subtitle)}</div>` : ''}
              <div class="ec-taped-card" style="transform:rotate(${(props.rotate != null ? props.rotate : -2.5)}deg);">
                <div class="ec-tape ec-tape-tl"></div>
                <div class="ec-tape ec-tape-br"></div>
                <div class="ec-cutout-visual">${visual}</div>
              </div>
            </div>`;
        }
      },
    };
  });
})();
