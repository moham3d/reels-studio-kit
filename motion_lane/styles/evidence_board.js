/* Style 1: evidence-board — Dark Cork Evidence Board 3D Fly-Over */
(function () {
  const ML = window.MotionLane;

  ML.registerStyle('evidence-board', function (stage, plan, ctx) {
    const isRtl = ctx.dir === 'rtl';
    const fontHead = isRtl ? "'Cairo', sans-serif" : "'Archivo', sans-serif";
    const fontBody = isRtl ? "'IBM Plex Sans Arabic', sans-serif" : "'Archivo', sans-serif";
    const fontHand = isRtl ? "'Playpen Sans Arabic', cursive" : "'Archivo', sans-serif";

    const beats = Array.isArray(plan.beats) && plan.beats.length ? plan.beats : [
      { id: 'b1', start_sec: 0, end_sec: 4, template: 'polaroid', text: 'Case File #01', subtitle: 'Classified', props: { kind: 'portrait' } },
    ];
    const totalDur = Math.max(
      Number(plan.duration_sec) || 0,
      beats.reduce((m, b) => Math.max(m, Number(b.end_sec) || 0), 3.0)
    );

    // Lay out pinned items on a 2400x3000 cork board in a readable zig-zag
    const boardW = 2400;
    const boardH = 3000;
    const items = beats.map((b, idx) => {
      const col = idx % 2 === 0 ? 0.34 : 0.66;
      const row = 0.16 + (idx / Math.max(1, beats.length - 1)) * 0.66;
      const u = b.props && typeof b.props.u === 'number' ? b.props.u : (beats.length === 1 ? 0.5 : col);
      const v = b.props && typeof b.props.v === 'number' ? b.props.v : (beats.length === 1 ? 0.45 : row);
      const rot = (idx % 2 === 0 ? -1 : 1) * (3 + (idx % 3) * 1.8);
      return {
        beat: b,
        idx,
        x: u * boardW,
        y: v * boardH,
        rot,
        template: String(b.template || 'polaroid').toLowerCase(),
      };
    });

    // Build red yarn SVG lines connecting consecutive pins
    const yarnPaths = items.slice(1).map((it, i) => {
      const prev = items[i];
      const mx = (prev.x + it.x) / 2;
      const my = (prev.y + it.y) / 2 + 48;
      return `<path d="M ${prev.x} ${prev.y - 170} Q ${mx} ${my} ${it.x} ${it.y - 170}" stroke="#9e141e" stroke-width="4.5" fill="none" opacity="0.72"/>`;
    }).join('');

    const cardsHtml = items.map((it) => {
      const b = it.beat;
      const tpl = it.template;
      const visual = ML.renderPropVisual(b.props || {}, tpl === 'map' ? 'map' : (tpl === 'report' ? 'document' : 'portrait'), {
        accent: '#c4121f', ink: '#3a2f29', bg: '#26201b',
      });

      let inner = '';
      if (tpl === 'sticky') {
        inner = `
          <div class="eb-sticky">
            <div class="eb-pin"></div>
            <div class="eb-sticky-title" style="font-family:${fontHand}">${ML.escHtml(b.text || '')}</div>
            ${b.subtitle ? `<div class="eb-sticky-sub" style="font-family:${fontBody}">${ML.escHtml(b.subtitle)}</div>` : ''}
          </div>`;
      } else if (tpl === 'report') {
        inner = `
          <div class="eb-report">
            <div class="eb-pin"></div>
            <div class="eb-stamp">CONFIDENTIAL</div>
            <div class="eb-report-head" style="font-family:${fontHead}">${ML.escHtml(b.text || '')}</div>
            ${b.subtitle ? `<div class="eb-report-sub" style="font-family:${fontBody}">${ML.escHtml(b.subtitle)}</div>` : ''}
            <div class="eb-report-body">${visual}</div>
          </div>`;
      } else if (tpl === 'lineup') {
        const names = (b.props && Array.isArray(b.props.names)) ? b.props.names.slice(0, 3) : [b.text || 'Suspect A', b.subtitle || 'Suspect B', 'Suspect C'];
        inner = `
          <div class="eb-lineup">
            ${names.map((nm, k) => `
              <div class="eb-mini-pol" data-lift="${k}">
                <div class="eb-mini-photo">${ML.renderPropVisual((b.props && b.props.cards && b.props.cards[k]) || { kind: 'portrait' }, 'portrait', { accent: '#c4121f', ink: '#3a2f29', bg: '#201b17' })}</div>
                <div class="eb-mini-cap" style="font-family:${fontBody}">${ML.escHtml(nm)}</div>
              </div>
            `).join('')}
          </div>`;
      } else {
        // Default polaroid / map
        inner = `
          <div class="eb-polaroid">
            <div class="eb-pin"></div>
            <div class="eb-photo">${visual}</div>
            <div class="eb-caption-wrap">
              <div class="eb-caption" id="eb-cap-${it.idx}" style="font-family:${fontBody}">${ML.escHtml(b.text || '')}</div>
              ${b.subtitle ? `<div class="eb-sub" style="font-family:${fontBody}">${ML.escHtml(b.subtitle)}</div>` : ''}
            </div>
            ${(b.props && b.props.circle) || b.accent_word ? `
              <svg class="eb-red-circle" id="eb-circ-${it.idx}" viewBox="0 0 460 120">
                <path d="M 35 64 C 42 18, 415 10, 428 58 C 438 98, 52 112, 24 68 C 18 52, 65 24, 145 20"
                  fill="none" stroke="#c4121f" stroke-width="6.5" stroke-linecap="round"
                  stroke-dasharray="1150" stroke-dashoffset="1150"/>
              </svg>` : ''}
          </div>`;
      }

      return `<div class="eb-item" id="eb-item-${it.idx}" style="left:${it.x}px; top:${it.y}px; transform:translate(-50%,-50%) rotate(${it.rot}deg);">${inner}</div>`;
    }).join('');

    stage.innerHTML = `
      <style>
        .eb-root { position:absolute; inset:0; background:#090706; overflow:hidden; perspective:1300px; }
        .eb-world { position:absolute; left:50%; top:50%; width:${boardW}px; height:${boardH}px; transform-style:preserve-3d; will-change:transform; }
        .eb-cork {
          position:absolute; inset:0;
          background-color:#5f4e3d;
          background-image:
            radial-gradient(rgba(25,16,10,0.34) 1px, transparent 1px),
            radial-gradient(rgba(165,134,98,0.18) 1px, transparent 1px),
            radial-gradient(ellipse at 50% 25%, rgba(140,115,85,0.45) 0%, rgba(45,35,26,0.88) 78%);
          background-size: 18px 18px, 27px 27px, 100% 100%;
          background-position: 0 0, 9px 11px, 0 0;
          border: 26px solid #2b2119;
          box-shadow: inset 0 0 220px rgba(0,0,0,0.75);
        }
        .eb-yarn { position:absolute; inset:0; width:${boardW}px; height:${boardH}px; pointer-events:none; filter:drop-shadow(0 6px 6px rgba(0,0,0,0.55)); }
        .eb-item { position:absolute; transform-origin:center center; }
        .eb-pin {
          position:absolute; top:-14px; left:50%; transform:translateX(-50%);
          width:26px; height:26px; border-radius:50%;
          background:radial-gradient(circle at 35% 30%, #e8454f, #9c0d17 70%);
          box-shadow:0 8px 14px rgba(0,0,0,0.65);
          z-index:5;
        }
        .eb-polaroid {
          width:470px; padding:24px 24px 36px; background:#b3a598;
          box-shadow:0 26px 50px rgba(0,0,0,0.68), inset 0 0 28px rgba(45,34,25,0.22);
          border-radius:4px; position:relative;
        }
        .eb-photo { width:422px; height:390px; background:#1c1714; overflow:hidden; position:relative; filter:sepia(0.18) contrast(1.05) brightness(0.88); }
        .eb-photo .prop-img { width:100%; height:100%; object-fit:cover; display:block; }
        .eb-caption-wrap { margin-top:20px; min-height:74px; text-align:center; position:relative; }
        .eb-caption { font-size:36px; font-weight:700; color:#231c17; line-height:1.25; }
        .eb-sub { font-size:24px; font-weight:500; color:#4b3f36; margin-top:6px; }
        .eb-red-circle { position:absolute; left:5px; bottom:18px; width:460px; height:120px; pointer-events:none; }
        .eb-sticky {
          width:390px; min-height:310px; padding:42px 32px; background:#b7a268;
          box-shadow:0 24px 44px rgba(0,0,0,0.62); position:relative;
          display:flex; flex-direction:column; justify-content:center; text-align:center;
        }
        .eb-sticky-title { font-size:40px; font-weight:700; color:#231a12; line-height:1.35; }
        .eb-sticky-sub { font-size:26px; color:#3d3023; margin-top:14px; }
        .eb-report {
          width:500px; padding:32px; background:#b6a99c;
          box-shadow:0 28px 52px rgba(0,0,0,0.68); position:relative;
        }
        .eb-stamp {
          position:absolute; top:22px; right:22px; padding:4px 12px;
          border:3px solid #c4121f; color:#c4121f; font-family:'Archivo',sans-serif;
          font-size:18px; font-weight:800; transform:rotate(8deg); opacity:0.85;
        }
        .eb-report-head { font-size:34px; font-weight:800; color:#221b16; margin-bottom:10px; }
        .eb-report-sub { font-size:24px; color:#483c34; margin-bottom:18px; }
        .eb-report-body { width:100%; height:310px; overflow:hidden; filter:sepia(0.15) brightness(0.9); }
        .eb-lineup { display:flex; gap:24px; align-items:flex-end; }
        .eb-mini-pol { width:260px; padding:14px 14px 22px; background:#b2a496; box-shadow:0 24px 44px rgba(0,0,0,0.7); border-radius:3px; }
        .eb-mini-photo { width:232px; height:240px; overflow:hidden; background:#1c1714; filter:sepia(0.2) brightness(0.86); }
        .eb-mini-cap { margin-top:12px; text-align:center; font-size:24px; font-weight:700; color:#231c17; }
        .eb-vignette {
          position:absolute; inset:0; pointer-events:none;
          background:
            radial-gradient(ellipse at 50% 34%, rgba(255,220,175,0.06) 0%, rgba(10,7,5,0.36) 52%, rgba(0,0,0,0.88) 100%),
            linear-gradient(to bottom, rgba(0,0,0,0.42) 0%, rgba(0,0,0,0) 16%, rgba(0,0,0,0) 76%, rgba(0,0,0,0.85) 100%);
        }
        .eb-fade { position:absolute; inset:0; background:#000; pointer-events:none; opacity:0; }
      </style>
      <div class="eb-root">
        <div class="eb-world" id="eb-world">
          <div class="eb-cork"></div>
          <svg class="eb-yarn" viewBox="0 0 ${boardW} ${boardH}">${yarnPaths}</svg>
          ${cardsHtml}
        </div>
        <div class="eb-vignette"></div>
        <div class="eb-fade" id="eb-fade"></div>
      </div>
    `;

    const worldEl = stage.querySelector('#eb-world');
    const fadeEl = stage.querySelector('#eb-fade');

    // Camera target per beat: tilted close-up (pitch 24..32, alternating roll +/-10..15)
    // Wide shots (template === 'wide' or 'lineup') use near-frontal pitch <= 8 deg
    function camForIndex(idx) {
      const it = items[ML.clamp(idx, 0, items.length - 1)];
      const isWide = it.template === 'wide' || it.template === 'lineup';
      return {
        x: it.x,
        y: it.y,
        scale: isWide ? 0.92 : 1.56,
        pitch: isWide ? 6 : 26 + (idx % 2) * 5,
        roll: isWide ? 0 : (idx % 2 === 0 ? -10 : 11),
      };
    }

    return {
      render(t) {
        // Find active beat
        let activeIdx = 0;
        for (let i = 0; i < beats.length; i++) {
          if (t >= (Number(beats[i].start_sec) || 0)) activeIdx = i;
        }
        const curBeat = beats[activeIdx];
        const bStart = Number(curBeat.start_sec) || 0;
        const bEnd = Number(curBeat.end_sec) || (bStart + 3.0);
        const bDur = Math.max(0.4, bEnd - bStart);
        const localT = Math.max(0, t - bStart);

        // Move -> Dwell rhythm: first 42% (capped 0.55..1.4s) moves smoothly, rest is strictly static dwell!
        const moveDur = ML.clamp(bDur * 0.42, 0.45, 1.35);
        const prevCam = activeIdx > 0 ? camForIndex(activeIdx - 1) : {
          x: items[0].x, y: items[0].y + 180, scale: 1.08, pitch: 14, roll: -4,
        };
        const targetCam = camForIndex(activeIdx);
        const isPullBack = targetCam.scale < prevCam.scale;
        const rawP = ML.clamp(localT / moveDur);
        const eased = isPullBack ? ML.easeOutCubic(rawP) : ML.easeInOutCubic(rawP);

        const cx = ML.lerp(prevCam.x, targetCam.x, eased);
        const cy = ML.lerp(prevCam.y, targetCam.y, eased);
        const sc = ML.lerp(prevCam.scale, targetCam.scale, eased);
        const pitch = ML.lerp(prevCam.pitch, targetCam.pitch, eased);
        const roll = ML.lerp(prevCam.roll, targetCam.roll, eased);

        // Focus item sits at ~42% from top of frame
        const tx = -cx;
        const ty = -cy - 70;
        worldEl.style.transform = `translate(-50%, -50%) scale(${sc.toFixed(4)}) rotateX(${pitch.toFixed(2)}deg) rotateZ(${roll.toFixed(2)}deg) translate3d(${(tx + boardW / 2).toFixed(1)}px, ${(ty + boardH / 2).toFixed(1)}px, 0px)`;

        // Animate typed captions & red scribble circles during dwell
        for (let i = 0; i < items.length; i++) {
          const b = beats[i];
          const s0 = Number(b.start_sec) || 0;
          const cap = stage.querySelector(`#eb-cap-${i}`);
          if (cap) {
            const typeStart = s0 + Math.min(0.6, ((Number(b.end_sec) || s0 + 3) - s0) * 0.3);
            const p = ML.clamp((t - typeStart) / 0.52);
            cap.setAttribute('style', `font-family:${fontBody}; ${ML.clipRevealStyle(p, isRtl)}`);
          }
          const circ = stage.querySelector(`#eb-circ-${i} path`);
          if (circ) {
            const cStart = s0 + 0.85;
            const cp = ML.easeOutCubic(ML.clamp((t - cStart) / 0.85));
            circ.setAttribute('stroke-dashoffset', String((1150 * (1 - cp)).toFixed(1)));
          }
        }

        // Fade in 0.45s, fade out last 0.85s
        let fadeOp = 0;
        if (t < 0.45) fadeOp = 1 - ML.easeOutCubic(t / 0.45);
        else if (t > totalDur - 0.85) fadeOp = ML.clamp((t - (totalDur - 0.85)) / 0.85);
        fadeEl.style.opacity = fadeOp.toFixed(3);
      },
    };
  });
})();
