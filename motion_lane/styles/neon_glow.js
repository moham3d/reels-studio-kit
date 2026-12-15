/* Style 3: neon-glow — Pure #000 Void + Neon Green/Red Feathered Glows */
(function () {
  const ML = window.MotionLane;

  ML.registerStyle('neon-glow', function (stage, plan, ctx) {
    const isRtl = ctx.dir === 'rtl';
    const fontMain = isRtl ? "'Readex Pro', 'Cairo', sans-serif" : "'Archivo', sans-serif";

    const beats = Array.isArray(plan.beats) && plan.beats.length ? plan.beats : [
      { id: 'b1', start_sec: 0, end_sec: 2.5, template: 'statement', text: 'GROWTH WINS', accent_word: 'GROWTH', tone: 'green' },
    ];

    stage.innerHTML = `
      <style>
        .ng-root {
          position:absolute; inset:0; background:#000000; overflow:hidden;
          font-family:${fontMain}; color:#fffefe;
        }
        .ng-glow-a, .ng-glow-b {
          position:absolute; border-radius:50%; pointer-events:none;
          filter:blur(40px);
        }
        .ng-stage-inner {
          position:absolute; left:96px; right:96px; top:160px; bottom:270px;
          display:flex; flex-direction:column; align-items:center; justify-content:center; gap:44px;
        }
        .ng-headline {
          font-size:84px; font-weight:800; line-height:1.14; text-align:center;
          color:#fffefe;
          text-shadow:0 0 16px rgba(255,255,255,0.55), 0 0 42px rgba(255,255,255,0.22);
        }
        .ng-accent-green {
          color:#3fff0d;
          text-shadow:0 0 18px rgba(63,255,13,0.72), 0 0 46px rgba(32,212,5,0.38);
        }
        .ng-accent-red {
          color:#ff2626;
          text-shadow:0 0 18px rgba(232,0,1,0.78), 0 0 46px rgba(165,0,1,0.42);
        }
        .ng-sub {
          font-size:34px; font-weight:600; color:rgba(255,255,255,0.72); text-align:center;
        }
        .ng-glass-card {
          width:100%; max-width:820px; border-radius:30px; padding:40px;
          background:rgba(255,255,255,0.06);
          border:1.5px solid rgba(255,255,255,0.16);
          box-shadow:0 24px 64px rgba(0,0,0,0.65);
          text-align:center;
        }
        .ng-counter {
          font-size:144px; font-weight:900; font-variant-numeric:tabular-nums;
          line-height:1.0;
        }
        .ng-break-card {
          padding:52px 72px; border-radius:32px;
          transform:perspective(900px) rotateX(8deg) rotateY(-8deg);
          font-size:96px; font-weight:900; color:#050805;
        }
      </style>
      <div class="ng-root">
        <div class="ng-glow-a" id="ng-ga"></div>
        <div class="ng-glow-b" id="ng-gb"></div>
        <div class="ng-stage-inner" id="ng-inner"></div>
      </div>
    `;

    const ga = stage.querySelector('#ng-ga');
    const gb = stage.querySelector('#ng-gb');
    const inner = stage.querySelector('#ng-inner');

    return {
      render(t) {
        let beat = null;
        for (let i = 0; i < beats.length; i++) {
          const s0 = Number(beats[i].start_sec) || 0;
          const s1 = Number(beats[i].end_sec) || (s0 + 2.2);
          if (t >= s0 && t < s1) { beat = beats[i]; break; }
        }
        if (!beat) {
          inner.innerHTML = '';
          ga.style.opacity = '0';
          gb.style.opacity = '0';
          return;
        }

        const bStart = Number(beat.start_sec) || 0;
        const bEnd = Number(beat.end_sec) || (bStart + 2.2);
        const bDur = Math.max(0.4, bEnd - bStart);
        const localT = t - bStart;

        const isRed = String(beat.tone || 'green').toLowerCase() === 'red';
        const glowHex = isRed ? '165, 0, 1' : '32, 212, 5';
        const accentHex = isRed ? '#ff2626' : '#3fff0d';
        const accentCls = isRed ? 'ng-accent-red' : 'ng-accent-green';

        // Dip-through-black on beat entry/exit (never hue-blend green->red into brown)
        const enterDur = Math.min(0.38, bDur * 0.35);
        const exitDur = Math.min(0.18, bDur * 0.18);
        let pIn = ML.easeOutExpo(ML.clamp(localT / enterDur));
        let pOut = localT > bDur - exitDur ? ML.clamp((bDur - localT) / exitDur) : 1;
        const vis = Math.min(pIn, pOut);

        ga.style.width = '780px'; ga.style.height = '780px';
        ga.style.top = '-240px'; ga.style.left = '-220px';
        ga.style.background = `radial-gradient(circle, rgba(${glowHex}, 0.56) 0%, rgba(${glowHex}, 0) 70%)`;
        ga.style.opacity = vis.toFixed(3);

        gb.style.width = '860px'; gb.style.height = '860px';
        gb.style.bottom = '-280px'; gb.style.right = '-240px';
        gb.style.background = `radial-gradient(circle, rgba(${glowHex}, 0.48) 0%, rgba(${glowHex}, 0) 70%)`;
        gb.style.opacity = vis.toFixed(3);

        const blurPx = (1 - pIn) * 10;
        const ty = (1 - pIn) * 26;
        inner.style.opacity = vis.toFixed(3);
        inner.style.filter = `blur(${blurPx.toFixed(2)}px)`;
        inner.style.transform = `translateY(${ty.toFixed(1)}px)`;

        const tpl = String(beat.template || 'statement').toLowerCase();
        const props = beat.props || {};
        const headHtml = `<div class="ng-headline">${ML.formatHeadline(beat.text || '', beat.accent_word || '', accentCls)}</div>`;

        if (tpl === 'mannequin') {
          inner.innerHTML = `
            <svg viewBox="0 0 280 300" width="280" height="300" style="filter:drop-shadow(0 0 28px rgba(${glowHex},0.55));">
              <defs>
                <linearGradient id="ngm" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stop-color="rgba(255,255,255,0.42)"/>
                  <stop offset="100%" stop-color="rgba(${glowHex},0.22)"/>
                </linearGradient>
              </defs>
              <circle cx="140" cy="96" r="56" fill="url(#ngm)" stroke="rgba(255,255,255,0.35)" stroke-width="2"/>
              <ellipse cx="122" cy="92" rx="6" ry="10" fill="#ffffff"/>
              <ellipse cx="158" cy="92" rx="6" ry="10" fill="#ffffff"/>
              <rect x="130" y="114" width="20" height="4" rx="2" fill="#ffffff" opacity="0.85"/>
              <path d="M52 288 C58 202, 92 172, 140 172 C188 172, 222 202, 228 288 Z" fill="url(#ngm)" stroke="rgba(255,255,255,0.3)" stroke-width="2"/>
            </svg>
            ${headHtml}
            ${beat.subtitle ? `<div class="ng-sub">${ML.escHtml(beat.subtitle)}</div>` : ''}`;
        } else if (tpl === 'counter') {
          const fromV = Number(props.from || 0);
          const toV = Number(props.to != null ? props.to : 100);
          const curV = Math.round(ML.lerp(fromV, toV, ML.clamp(localT / Math.max(0.3, bDur * 0.65))));
          const prefix = props.prefix || '';
          const suffix = props.suffix || '';
          inner.innerHTML = `
            <div class="ng-glass-card">
              <div class="ng-counter ${accentCls}">${ML.escHtml(prefix)}${curV.toLocaleString('en-US')}${ML.escHtml(suffix)}</div>
              ${beat.subtitle ? `<div class="ng-sub" style="margin-top:16px;">${ML.escHtml(beat.subtitle)}</div>` : ''}
            </div>
            ${headHtml}`;
        } else if (tpl === 'graph') {
          const drawP = ML.easeOutExpo(ML.clamp(localT / Math.max(0.4, bDur * 0.65)));
          const dash = (680 * (1 - drawP)).toFixed(1);
          const pathD = isRed
            ? 'M 40 70 C 180 75, 290 130, 420 210 C 500 260, 560 285, 640 295'
            : 'M 40 290 C 170 280, 260 215, 360 140 C 460 65, 550 55, 640 42';
          inner.innerHTML = `
            <div class="ng-glass-card">
              <svg viewBox="0 0 680 340" width="100%" height="320">
                <g stroke="rgba(255,255,255,0.12)" stroke-width="1.5">
                  <line x1="40" y1="60" x2="640" y2="60"/>
                  <line x1="40" y1="150" x2="640" y2="150"/>
                  <line x1="40" y1="240" x2="640" y2="240"/>
                </g>
                <path d="${pathD}" fill="none" stroke="${accentHex}" stroke-width="8" stroke-linecap="round"
                  stroke-dasharray="680" stroke-dashoffset="${dash}"
                  style="filter:drop-shadow(0 0 16px ${accentHex});"/>
              </svg>
            </div>
            ${headHtml}`;
        } else if (tpl === 'crowd') {
          const highlight = Number(props.highlight_index != null ? props.highlight_index : 7);
          const dots = Array.from({ length: 15 }, (_, k) => {
            const isHi = k === highlight;
            const c = isHi ? accentHex : 'rgba(255,255,255,0.75)';
            const glow = isHi ? `filter:drop-shadow(0 0 18px ${accentHex});` : '';
            return `<svg viewBox="0 0 64 80" width="68" height="84" style="${glow}">
              <circle cx="32" cy="22" r="13" fill="${c}"/>
              <path d="M12 74 C14 48, 22 40, 32 40 C42 40, 50 48, 52 74 Z" fill="${c}"/>
            </svg>`;
          }).join('');
          inner.innerHTML = `
            <div style="display:grid;grid-template-columns:repeat(5,1fr);gap:24px;padding:18px;">${dots}</div>
            ${headHtml}`;
        } else if (tpl === 'break-card') {
          const pop = ML.springPop(ML.clamp(localT / 0.35));
          inner.innerHTML = `
            <div class="ng-break-card" style="background:${accentHex};box-shadow:0 24px 80px rgba(${glowHex},0.65);transform:perspective(900px) rotateX(8deg) rotateY(-8deg) scale(${(0.88 + 0.12 * pop).toFixed(3)});">
              ${ML.escHtml(beat.text || 'BREAK')}
            </div>
            ${beat.subtitle ? `<div class="ng-sub">${ML.escHtml(beat.subtitle)}</div>` : ''}`;
        } else {
          inner.innerHTML = headHtml + (beat.subtitle ? `<div class="ng-sub">${ML.escHtml(beat.subtitle)}</div>` : '');
        }
      },
    };
  });
})();
