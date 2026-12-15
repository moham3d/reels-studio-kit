/* Style 2: glass-ui — Clean Pale-Blue Grid + Floating Glossy Spheres + Glass App Cards */
(function () {
  const ML = window.MotionLane;

  ML.registerStyle('glass-ui', function (stage, plan, ctx) {
    const isRtl = ctx.dir === 'rtl';
    const fontMain = isRtl ? "'Cairo', 'Readex Pro', sans-serif" : "'Archivo', sans-serif";
    const topPillText = (plan.meta && plan.meta.pill) || plan.title || (isRtl ? 'شرح خطوة بخطوة' : 'STEP-BY-STEP');

    const beats = Array.isArray(plan.beats) && plan.beats.length ? plan.beats : [
      { id: 'b1', start_sec: 0, end_sec: 3.5, template: 'hero', text: 'Build Smarter Workflows', accent_word: 'Smarter' },
    ];

    stage.innerHTML = `
      <style>
        .gu-root {
          position:absolute; inset:0; overflow:hidden;
          background-color:#eef4ff;
          background-image:
            linear-gradient(to right, rgba(72,126,232,0.09) 1px, transparent 1px),
            linear-gradient(to bottom, rgba(72,126,232,0.09) 1px, transparent 1px);
          background-size:54px 54px;
          font-family:${fontMain};
          color:#13213c;
        }
        .gu-blob-1 {
          position:absolute; width:640px; height:640px; border-radius:50%;
          top:-140px; left:-120px;
          background:radial-gradient(circle, rgba(114,173,255,0.34), rgba(114,173,255,0) 70%);
        }
        .gu-blob-2 {
          position:absolute; width:720px; height:720px; border-radius:50%;
          bottom:-180px; right:-150px;
          background:radial-gradient(circle, rgba(92,150,255,0.30), rgba(92,150,255,0) 70%);
        }
        .gu-sphere {
          position:absolute; border-radius:50%;
          background:radial-gradient(circle at 32% 28%, #ffffff 0%, #c8e0ff 38%, #6aa4ff 78%, #3c79ec 100%);
          box-shadow:0 24px 48px rgba(45,103,220,0.22), inset -8px -12px 24px rgba(24,62,158,0.28);
        }
        .gu-pill {
          position:absolute; top:146px; left:50%; transform:translateX(-50%);
          padding:14px 34px; border-radius:999px;
          background:rgba(255,255,255,0.82); border:1.5px solid rgba(85,138,242,0.24);
          box-shadow:0 12px 32px rgba(40,94,204,0.12);
          font-size:28px; font-weight:700; color:#2456c4; white-space:nowrap;
        }
        .gu-decor-bottom {
          position:absolute; left:86px; right:86px; bottom:170px; height:180px;
          display:flex; align-items:flex-end; justify-content:space-between; pointer-events:none; opacity:0.65;
        }
        .gu-bar { width:18px; border-radius:999px; background:linear-gradient(to top, rgba(61,123,245,0.35), rgba(140,185,255,0.12)); }
        .gu-yellow-dot {
          position:absolute; width:28px; height:28px; border-radius:50%;
          background:radial-gradient(circle at 35% 30%, #fff4a3, #f5b920 75%);
          box-shadow:0 6px 18px rgba(245,185,32,0.45);
          bottom:248px; right:128px;
        }
        .gu-content {
          position:absolute; left:86px; right:86px; top:310px; bottom:560px;
          display:flex; flex-direction:column; align-items:center; justify-content:center; gap:36px;
        }
        .gu-headline {
          font-size:74px; font-weight:800; line-height:1.18; text-align:center; color:#111f3a;
          max-width:900px;
        }
        .gu-accent-blue {
          background:linear-gradient(135deg, #1b64f2 0%, #3aa0ff 100%);
          -webkit-background-clip:text; -webkit-text-fill-color:transparent;
        }
        .gu-accent-warn {
          background:linear-gradient(135deg, #ea580c 0%, #f59e0b 100%);
          -webkit-background-clip:text; -webkit-text-fill-color:transparent;
        }
        .gu-accent-ok {
          background:linear-gradient(135deg, #059669 0%, #22c55e 100%);
          -webkit-background-clip:text; -webkit-text-fill-color:transparent;
        }
        .gu-card {
          width:100%; max-width:860px; border-radius:36px; padding:38px 40px;
          background:rgba(255,255,255,0.88);
          border:1.5px solid rgba(255,255,255,0.95);
          box-shadow:0 28px 70px rgba(36,92,204,0.15), 0 4px 18px rgba(36,92,204,0.08);
          position:relative;
        }
        .gu-win-dots { display:flex; gap:10px; margin-bottom:24px; }
        .gu-win-dot { width:14px; height:14px; border-radius:50%; background:#d2dff7; }
        .gu-btn {
          display:inline-flex; align-items:center; justify-content:center;
          padding:18px 38px; border-radius:18px;
          background:linear-gradient(135deg, #2563eb, #3b82f6);
          color:#fff; font-size:32px; font-weight:700;
          box-shadow:0 14px 28px rgba(37,99,235,0.3);
          transform-origin:center center;
        }
        .gu-step-badge {
          display:inline-flex; align-items:center; justify-content:center;
          width:64px; height:64px; border-radius:20px;
          background:linear-gradient(135deg, #2563eb, #60a5fa);
          color:#fff; font-size:34px; font-weight:800; margin-bottom:18px;
        }
        .gu-card-title { font-size:38px; font-weight:700; color:#152544; margin-bottom:12px; }
        .gu-card-sub { font-size:28px; font-weight:500; color:#526587; line-height:1.45; }
        .gu-prog-track { width:100%; height:18px; border-radius:999px; background:#e2ecff; overflow:hidden; margin-top:24px; }
        .gu-prog-fill { height:100%; border-radius:999px; background:linear-gradient(90deg, #2563eb, #38bdf8); }
        .gu-cursor { position:absolute; width:46px; height:46px; pointer-events:none; filter:drop-shadow(0 8px 14px rgba(15,35,85,0.28)); }
        .gu-click-ring {
          position:absolute; width:84px; height:84px; border-radius:50%;
          border:4px solid #2563eb; pointer-events:none; transform:translate(-50%,-50%);
        }
        .gu-compare { display:grid; grid-template-columns:1fr 1fr; gap:24px; width:100%; }
        .gu-compare-box { padding:30px; border-radius:28px; background:rgba(255,255,255,0.88); box-shadow:0 20px 50px rgba(36,92,204,0.13); text-align:center; }
        .gu-cta-row { display:flex; gap:24px; justify-content:center; margin-top:14px; }
        .gu-cta-chip { padding:20px 42px; border-radius:22px; font-size:34px; font-weight:800; background:#fff; color:#1d4ed8; box-shadow:0 16px 36px rgba(36,92,204,0.15); }
      </style>
      <div class="gu-root">
        <div class="gu-blob-1"></div>
        <div class="gu-blob-2"></div>
        <div class="gu-sphere" id="gu-s1" style="width:128px;height:128px;top:220px;left:72px;"></div>
        <div class="gu-sphere" id="gu-s2" style="width:94px;height:94px;top:290px;right:84px;"></div>
        <div class="gu-sphere" id="gu-s3" style="width:154px;height:154px;bottom:290px;left:96px;"></div>
        <div class="gu-pill">${ML.escHtml(topPillText)}</div>
        <div class="gu-content" id="gu-content"></div>
        <div class="gu-decor-bottom">
          ${[62, 108, 78, 134, 92, 148, 86, 118, 68].map((h) => `<div class="gu-bar" style="height:${h}px"></div>`).join('')}
        </div>
        <div class="gu-yellow-dot" id="gu-ydot"></div>
      </div>
    `;

    const contentEl = stage.querySelector('#gu-content');
    const s1 = stage.querySelector('#gu-s1');
    const s2 = stage.querySelector('#gu-s2');
    const s3 = stage.querySelector('#gu-s3');

    return {
      render(t) {
        // Gentle persistent sphere float
        s1.style.transform = `translateY(${(Math.sin(t * 1.1) * 14).toFixed(1)}px)`;
        s2.style.transform = `translateY(${(Math.cos(t * 1.3) * 12).toFixed(1)}px)`;
        s3.style.transform = `translateY(${(Math.sin(t * 0.9 + 1.2) * 16).toFixed(1)}px)`;

        let beat = null;
        let beatIdx = -1;
        for (let i = 0; i < beats.length; i++) {
          const s0 = Number(beats[i].start_sec) || 0;
          const s1t = Number(beats[i].end_sec) || (s0 + 3.0);
          if (t >= s0 && t < s1t) {
            beat = beats[i];
            beatIdx = i;
            break;
          }
        }
        if (!beat) {
          contentEl.innerHTML = '';
          return;
        }

        const bStart = Number(beat.start_sec) || 0;
        const bEnd = Number(beat.end_sec) || (bStart + 3.0);
        const bDur = Math.max(0.6, bEnd - bStart);
        const localT = t - bStart;

        // Blur-in + rise + scale (0.38s), hold, blur-out + shrink (0.27s) + 0.12s clean gap
        const gap = Math.min(0.12, bDur * 0.08);
        const exitDur = Math.min(0.27, bDur * 0.22);
        const enterDur = Math.min(0.38, bDur * 0.30);
        const visEnd = bDur - gap;

        if (localT >= visEnd) {
          contentEl.innerHTML = '';
          return;
        }

        let op = 1, blurPx = 0, ty = 0, sc = 1;
        if (localT < enterDur) {
          const p = ML.easeOutExpo(localT / enterDur);
          op = p;
          blurPx = (1 - p) * 12;
          ty = (1 - p) * 28;
          sc = ML.lerp(0.94, 1.0, p);
        } else if (localT > visEnd - exitDur) {
          const p = ML.easeOutCubic((localT - (visEnd - exitDur)) / exitDur);
          op = 1 - p;
          blurPx = p * 12;
          ty = -p * 16;
          sc = ML.lerp(1.0, 0.94, p);
        }

        const tone = String(beat.tone || 'blue').toLowerCase();
        const accentCls = tone === 'warning' || tone === 'red' ? 'gu-accent-warn'
          : (tone === 'success' || tone === 'green' ? 'gu-accent-ok' : 'gu-accent-blue');
        const headHtml = `<div class="gu-headline">${ML.formatHeadline(beat.text || '', beat.accent_word || '', accentCls)}</div>`;
        const tpl = String(beat.template || 'app-card').toLowerCase();
        const props = beat.props || {};

        let bodyHtml = '';
        if (tpl === 'app-card') {
          const clickAt = Math.min(bDur * 0.45, 1.0);
          const curP = ML.easeOutExpo(ML.clamp(localT / Math.max(0.25, clickAt)));
          const cx = ML.lerp(isRtl ? 140 : 680, 430, curP);
          const cy = ML.lerp(340, 225, curP);
          const clickDelta = localT - clickAt;
          const pressScale = clickDelta >= 0 && clickDelta < 0.18 ? (1 - 0.07 * Math.sin((clickDelta / 0.18) * Math.PI)) : 1;
          const ringP = clickDelta >= 0 && clickDelta < 0.45 ? (clickDelta / 0.45) : -1;
          bodyHtml = `
            <div class="gu-card">
              <div class="gu-win-dots"><span class="gu-win-dot"></span><span class="gu-win-dot"></span><span class="gu-win-dot"></span></div>
              <div class="gu-card-title">${ML.escHtml(props.card_title || beat.subtitle || (isRtl ? 'لوحة التحكم' : 'Workspace'))}</div>
              <div class="gu-card-sub">${ML.escHtml(props.card_body || (isRtl ? 'اضغط لتشغيل الخطوة تلقائياً' : 'Click to run this step automatically'))}</div>
              <div style="margin-top:28px;text-align:center;">
                <span class="gu-btn" style="transform:scale(${pressScale.toFixed(3)})">${ML.escHtml(props.button || (isRtl ? 'ابدأ الآن' : 'Run Step'))}</span>
              </div>
              ${ringP >= 0 ? `<div class="gu-click-ring" style="left:${cx}px;top:${cy}px;opacity:${(1 - ringP).toFixed(2)};transform:translate(-50%,-50%) scale(${(0.4 + ringP * 1.1).toFixed(2)});"></div>` : ''}
              <svg class="gu-cursor" style="left:${cx}px;top:${cy}px;" viewBox="0 0 36 36">
                <path d="M6 4 L29 17 L18 20 L14 31 Z" fill="#13213c" stroke="#ffffff" stroke-width="2.5" stroke-linejoin="round"/>
              </svg>
            </div>`;
        } else if (tpl === 'step-card') {
          const pct = Math.round(ML.easeOutExpo(ML.clamp(localT / Math.max(0.4, bDur * 0.55))) * (Number(props.progress) || 84));
          bodyHtml = `
            <div class="gu-card">
              <div class="gu-step-badge">${ML.escHtml(props.step || (beatIdx + 1))}</div>
              <div class="gu-card-title">${ML.escHtml(props.card_title || beat.subtitle || '')}</div>
              <div class="gu-card-sub">${ML.escHtml(props.card_body || '')}</div>
              <div class="gu-prog-track"><div class="gu-prog-fill" style="width:${pct}%"></div></div>
            </div>`;
        } else if (tpl === 'compare') {
          bodyHtml = `
            <div class="gu-compare">
              <div class="gu-compare-box">
                <div class="gu-card-sub" style="color:#ea580c;font-weight:700;">${ML.escHtml(props.left_label || (isRtl ? 'قبل' : 'Before'))}</div>
                <div class="gu-card-title" style="margin-top:10px;">${ML.escHtml(props.left_value || '—')}</div>
              </div>
              <div class="gu-compare-box">
                <div class="gu-card-sub" style="color:#059669;font-weight:700;">${ML.escHtml(props.right_label || (isRtl ? 'بعد' : 'After'))}</div>
                <div class="gu-card-title" style="margin-top:10px;">${ML.escHtml(props.right_value || '✓')}</div>
              </div>
            </div>`;
        } else if (tpl === 'cta') {
          bodyHtml = `
            <div class="gu-cta-row">
              <div class="gu-cta-chip">${ML.escHtml(props.cta_1 || (isRtl ? 'احفظ الفيديو' : 'Save'))}</div>
              <div class="gu-cta-chip">${ML.escHtml(props.cta_2 || (isRtl ? 'تابع للمزيد' : 'Follow'))}</div>
            </div>`;
        } else if (beat.subtitle) {
          bodyHtml = `<div class="gu-card-sub" style="text-align:center;font-size:34px;">${ML.escHtml(beat.subtitle)}</div>`;
        }

        contentEl.style.opacity = op.toFixed(3);
        contentEl.style.filter = `blur(${blurPx.toFixed(2)}px)`;
        contentEl.style.transform = `translateY(${ty.toFixed(1)}px) scale(${sc.toFixed(4)})`;
        contentEl.innerHTML = headHtml + bodyHtml;
      },
    };
  });
})();
