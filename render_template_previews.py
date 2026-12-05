#!/usr/bin/env python3
"""Render 5 crisp 9:16 (540x960) template preview PNGs into static/templates/."""
import os
import subprocess
import tempfile

OUT_DIR = "/home/ubuntu/reels-studio-kit/static/templates"
os.makedirs(OUT_DIR, exist_ok=True)
CHROME = "/opt/google/chrome/chrome"

COMMON_HEAD = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<style>
@import url('https://fonts.googleapis.com/css2?family=Cairo:wght@600;700;800;900&display=swap');
* { box-sizing: border-box; margin: 0; padding: 0; }
body { width: 540px; height: 960px; overflow: hidden; font-family: 'Cairo', 'DejaVu Sans', sans-serif; }
</style></head>"""

TEMPLATES = {
    "editorial-paper": COMMON_HEAD + """<body style="background:#efe9d8;color:#2b2b2b;padding:24px;display:flex;">
<div style="border:2px solid #2b2b2b;padding:6px;width:100%;height:100%;display:flex;">
  <div style="border:1px solid #2b2b2b;width:100%;height:100%;padding:26px 24px;display:flex;flex-direction:column;justify-content:space-between;position:relative;">
    <div style="display:flex;justify-content:space-between;align-items:center;font-size:16px;color:#555;">
      <span></span>
      <span>تعرف؟</span>
    </div>
    <div style="text-align:center;margin-top:10px;">
      <div style="color:#8b3a2b;font-size:20px;font-weight:700;">جسم الإنسان · علوم</div>
      <div style="width:90px;height:1.5px;background:#2b2b2b;margin:12px auto 26px;"></div>
      <div style="font-size:34px;font-weight:800;line-height:1.45;">قرص <span style="color:#4a7c9b;">المسكّن</span> بينزل بطنك...</div>
      <div style="width:90px;height:1.5px;background:#2b2b2b;margin:26px auto 0;"></div>
    </div>
    <div style="height:310px;background-image:linear-gradient(to right, rgba(43,43,43,0.08) 1px, transparent 1px),linear-gradient(to bottom, rgba(43,43,43,0.08) 1px, transparent 1px);background-size:24px 24px;display:flex;align-items:center;justify-content:space-around;padding:12px;">
      <svg width="210" height="260" viewBox="0 0 210 260" fill="none">
        <circle cx="105" cy="48" r="28" fill="#d9c3a5" stroke="#2b2b2b" stroke-width="2.5"/>
        <path d="M52 105 C52 82, 158 82, 158 105 L168 235 L42 235 Z" fill="#d9c3a5" stroke="#2b2b2b" stroke-width="2.5"/>
        <rect x="65" y="108" width="34" height="58" rx="14" fill="#e6dcc8" stroke="#2b2b2b" stroke-width="1.8"/>
        <rect x="111" y="108" width="34" height="58" rx="14" fill="#e6dcc8" stroke="#2b2b2b" stroke-width="1.8"/>
        <path d="M105 56 L105 142" stroke="#b95a3c" stroke-width="4"/>
        <ellipse cx="110" cy="158" rx="22" ry="26" fill="#c4512d" stroke="#2b2b2b" stroke-width="2"/>
        <path d="M72 192 Q105 178 138 195 Q125 220 75 215 Z" fill="#9e3d24" stroke="#2b2b2b" stroke-width="2"/>
        <circle cx="105" cy="56" r="14" stroke="#b95a3c" stroke-width="2" stroke-dasharray="4 3"/>
      </svg>
      <div style="display:flex;flex-direction:column;align-items:center;gap:14px;">
        <svg width="78" height="78" viewBox="0 0 80 80" fill="none">
          <circle cx="40" cy="40" r="34" stroke="#8c8370" stroke-width="2.5" fill="#ebe4d1"/>
          <line x1="40" y1="40" x2="40" y2="18" stroke="#2b2b2b" stroke-width="2.5"/>
          <line x1="40" y1="40" x2="54" y2="40" stroke="#8b3a2b" stroke-width="2.5"/>
        </svg>
        <div style="border:1.5px solid #8c8370;padding:6px 18px;border-radius:6px;background:#ebe4d1;font-size:20px;font-weight:700;">
          <span style="color:#a8432a;">0</span> دقيقة
        </div>
      </div>
    </div>
    <div style="text-align:center;font-size:15px;color:#777;padding-bottom:14px;">؟ تعرف؟ | @taaraf_eg</div>
  </div>
</div></body></html>""",

    "cinematic-flow": COMMON_HEAD + """<body style="background:radial-gradient(circle at 50% 35%, #2b1d12 0%, #090c14 75%);color:#fff;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:rgba(13,18,32,0.86);border:2px solid #38bdf8;border-radius:18px;padding:18px 22px;box-shadow:0 0 32px rgba(56,189,248,0.28);text-align:center;">
  <div style="font-size:14px;color:#38bdf8;font-weight:800;letter-spacing:1px;">✨ GOOGLE FLOW + VEO 9:16</div>
  <div style="font-size:28px;font-weight:900;margin-top:4px;">مشاهد فيديو سينمائية حية</div>
  <div style="font-size:16px;color:#cbd5e1;margin-top:4px;">حركة حقيقية + طبقات VFX + كابشن</div>
</div>
<div style="text-align:center;">
  <div style="font-size:90px;filter:drop-shadow(0 0 28px rgba(245,158,11,0.5));">🦖</div>
  <div style="font-size:18px;color:#fbbf24;font-weight:700;margin-top:8px;">فيديوهات 9:16 متصلة بدون تقطيع</div>
</div>
<div style="background:rgba(10,12,18,0.82);border:1.5px solid rgba(255,255,255,0.16);border-radius:16px;padding:16px 20px;text-align:center;font-size:26px;font-weight:800;line-height:1.45;">
  العصافير اللي على شباكك... <span style="color:#fbbf24;">سلالة ديناصورات!</span>
</div></body></html>""",

    "ken-burns-hybrid": COMMON_HEAD + """<body style="background:linear-gradient(180deg, #1b1128 0%, #2c1810 50%, #0b0f19 100%);color:#fff;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:rgba(15,23,42,0.9);border:2px solid #f59e0b;border-radius:18px;padding:18px 22px;text-align:center;">
  <div style="font-size:14px;color:#fbbf24;font-weight:800;">📊 عداد حقائق متحرك</div>
  <div style="font-size:46px;font-weight:900;color:#fff;margin:2px 0;">+18,000</div>
  <div style="font-size:16px;color:#94a3b8;">نوع طيور عايشة لحد النهاردة</div>
</div>
<div style="border:2px dashed rgba(251,191,36,0.45);border-radius:20px;padding:34px 20px;text-align:center;background:rgba(0,0,0,0.28);">
  <div style="font-size:74px;">🖼️</div>
  <div style="font-size:22px;font-weight:800;color:#fde68a;margin-top:8px;">صور 9:16 + حركة Ken Burns</div>
  <div style="font-size:15px;color:#cbd5e1;margin-top:6px;">تقريب وإزاحة ناعمة 30fps + Stickman</div>
</div>
<div style="background:rgba(10,12,18,0.85);border-radius:16px;padding:16px 20px;text-align:center;font-size:25px;font-weight:800;">
  صور ثابتة تتحول لفيديو حي بتكلفة أقل وسرعة أعلى
</div></body></html>""",

    "stickman-dark": COMMON_HEAD + """<body style="background:#080d1a;color:#fff;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:#111827;border:2px solid #22d3ee;border-radius:18px;padding:18px 20px;text-align:center;">
  <div style="font-size:14px;color:#22d3ee;font-weight:800;">⚡ بدون صور AI — سريع جداً</div>
  <div style="font-size:28px;font-weight:900;margin-top:4px;">ستيك مان + موشن كوبي</div>
</div>
<div style="background:#0f172a;border:1.5px solid #1e293b;border-radius:20px;padding:28px 20px;text-align:center;">
  <svg width="160" height="160" viewBox="0 0 160 160" fill="none">
    <circle cx="80" cy="36" r="18" stroke="#22d3ee" stroke-width="5"/>
    <line x1="80" y1="54" x2="80" y2="108" stroke="#22d3ee" stroke-width="5" stroke-linecap="round"/>
    <line x1="80" y1="70" x2="48" y2="92" stroke="#38bdf8" stroke-width="5" stroke-linecap="round"/>
    <line x1="80" y1="70" x2="114" y2="56" stroke="#fbbf24" stroke-width="5" stroke-linecap="round"/>
    <line x1="80" y1="108" x2="56" y2="145" stroke="#22d3ee" stroke-width="5" stroke-linecap="round"/>
    <line x1="80" y1="108" x2="106" y2="145" stroke="#22d3ee" stroke-width="5" stroke-linecap="round"/>
  </svg>
  <div style="display:flex;justify-content:space-around;margin-top:18px;font-size:15px;font-weight:800;">
    <span style="background:#1e293b;padding:6px 12px;border-radius:10px;color:#38bdf8;">1. الفكرة</span>
    <span style="background:#1e293b;padding:6px 12px;border-radius:10px;color:#fbbf24;">2. التفسير</span>
    <span style="background:#1e293b;padding:6px 12px;border-radius:10px;color:#4ade80;">3. الخلاصة</span>
  </div>
</div>
<div style="background:rgba(15,23,42,0.9);border:1.5px solid #334155;border-radius:16px;padding:16px;text-align:center;font-size:24px;font-weight:800;">
  شرح سريع بـ Stickman وكروت زجاجية متحركة
</div></body></html>""",

    "split-compare": COMMON_HEAD + """<body style="background:#0b0f19;color:#fff;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="text-align:center;font-size:28px;font-weight:900;color:#f8fafc;">مقارنة بصرية <span style="color:#f59e0b;">VS</span></div>
<div style="display:flex;flex-direction:column;gap:18px;">
  <div style="background:linear-gradient(135deg,#1e3a5f,#0f172a);border:2px solid #38bdf8;border-radius:20px;padding:28px 20px;text-align:center;">
    <div style="font-size:16px;color:#7dd3fc;font-weight:700;">الستيجوصور</div>
    <div style="font-size:42px;font-weight:900;margin-top:6px;">150 مليون سنة</div>
  </div>
  <div style="text-align:center;font-size:26px;font-weight:900;color:#fbbf24;">⚡ الفرق 66 مليون سنة ⚡</div>
  <div style="background:linear-gradient(135deg,#4c1d24,#0f172a);border:2px solid #fb7185;border-radius:20px;padding:28px 20px;text-align:center;">
    <div style="font-size:16px;color:#fda4af;font-weight:700;">التيرانوصور</div>
    <div style="font-size:42px;font-weight:900;margin-top:6px;">72 مليون سنة</div>
  </div>
</div>
<div style="background:rgba(15,23,42,0.9);border-radius:16px;padding:16px;text-align:center;font-size:24px;font-weight:800;">
  مثالي للمقارنات والأرقام والتواريخ المتضادة
</div></body></html>""",

    "pop-coral": COMMON_HEAD + """<body style="background:linear-gradient(160deg,#ff758c 0%,#ff9a76 55%,#ffd166 100%);color:#1e293b;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:#fffdf7;border-radius:24px;padding:18px 22px;box-shadow:0 12px 28px rgba(190,45,60,0.18);text-align:center;">
  <div style="display:inline-block;background:#ff6b6b;color:#fff;font-size:14px;font-weight:800;padding:4px 14px;border-radius:999px;">☀️ معلومة مبهجة</div>
  <div style="font-size:30px;font-weight:900;margin-top:8px;color:#0f172a;">ليه <span style="color:#ff595e;">الضحك</span> بيقوّي المناعة؟</div>
</div>
<div style="background:rgba(255,255,255,0.9);border-radius:28px;padding:30px 20px;text-align:center;box-shadow:0 12px 30px rgba(0,0,0,0.1);">
  <div style="font-size:86px;">🌈</div>
  <div style="font-size:22px;font-weight:800;color:#e63946;margin-top:8px;">ستايل كورال مشمس</div>
  <div style="font-size:15px;color:#475569;margin-top:4px;">كروت بيضاء ناعمة + ألوان دافية مبهجة</div>
</div>
<div style="background:#0f172a;color:#fff;border-radius:18px;padding:16px 20px;text-align:center;font-size:24px;font-weight:800;">
  15 دقيقة ضحك في اليوم = <span style="color:#ffd166;">طاقة إيجابية!</span>
</div></body></html>""",

    "mint-breeze": COMMON_HEAD + """<body style="background:linear-gradient(170deg,#06d6a0 0%,#38bdf8 60%,#4f46e5 100%);color:#0f172a;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:#ffffff;border-radius:24px;padding:18px 22px;box-shadow:0 12px 28px rgba(6,95,70,0.2);text-align:center;">
  <div style="display:inline-block;background:#06d6a0;color:#064e3b;font-size:14px;font-weight:800;padding:4px 14px;border-radius:999px;">🌿 صحة وعلوم</div>
  <div style="font-size:30px;font-weight:900;margin-top:8px;">سر <span style="color:#0284c7;">المياه</span> في تنشيط المخ!</div>
</div>
<div style="background:rgba(255,255,255,0.92);border-radius:28px;padding:30px 20px;text-align:center;">
  <div style="font-size:84px;">💧</div>
  <div style="font-size:44px;font-weight:900;color:#059669;">+30%</div>
  <div style="font-size:17px;font-weight:700;color:#334155;">تركيز أسرع في 10 دقايق</div>
</div>
<div style="background:rgba(255,255,255,0.95);border-radius:18px;padding:16px 20px;text-align:center;font-size:24px;font-weight:800;color:#0f172a;">
  ألوان نعناع وسماوي منعشة ومريحة للعين
</div></body></html>""",

    "lavender-dream": COMMON_HEAD + """<body style="background:linear-gradient(165deg,#c77dff 0%,#f7a8b8 55%,#fde2e4 100%);color:#2d1b4e;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:#fff9fb;border:2px solid #e0aaff;border-radius:24px;padding:18px 22px;text-align:center;">
  <div style="font-size:14px;color:#9d4edd;font-weight:800;">✨ لايف ستايل وحقائق لطيفة</div>
  <div style="font-size:30px;font-weight:900;margin-top:6px;">إزاي <span style="color:#c9184a;">الموسيقى</span> بتغيّر مودك؟</div>
</div>
<div style="background:rgba(255,255,255,0.88);border-radius:28px;padding:32px 20px;text-align:center;box-shadow:0 14px 30px rgba(157,78,221,0.16);">
  <div style="font-size:82px;">🎧</div>
  <div style="font-size:22px;font-weight:800;color:#7b2cbf;margin-top:8px;">باستيل لافندر ووردي</div>
  <div style="font-size:15px;color:#5a189a;margin-top:4px;">حركة ناعمة + كروت دائرية أنيقة</div>
</div>
<div style="background:#3c096c;color:#fff;border-radius:18px;padding:16px 20px;text-align:center;font-size:24px;font-weight:800;">
  النغمة الصح ترفع الدوبامين في <span style="color:#ffccd5;">ثواني!</span>
</div></body></html>""",

    "sunset-citrus": COMMON_HEAD + """<body style="background:linear-gradient(160deg,#ff7b00 0%,#ff006e 60%,#8338ec 100%);color:#fff;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:rgba(255,255,255,0.18);backdrop-filter:blur(10px);border:2px solid rgba(255,255,255,0.45);border-radius:24px;padding:18px 22px;text-align:center;">
  <div style="font-size:14px;color:#ffe66d;font-weight:800;">🔥 طاقة وحيوية</div>
  <div style="font-size:30px;font-weight:900;margin-top:6px;">أسرع 3 عادات صباحية للتركيز!</div>
</div>
<div style="background:rgba(15,23,42,0.38);border:2px solid rgba(255,230,109,0.55);border-radius:28px;padding:30px 20px;text-align:center;">
  <div style="font-size:84px;">⚡</div>
  <div style="font-size:23px;font-weight:900;color:#ffe66d;margin-top:8px;">غروب سيتروس مبهج</div>
  <div style="font-size:15px;color:#fff;margin-top:4px;">برتقالي + ماجنتا + بنفسجي مشرق</div>
</div>
<div style="background:#ffffff;color:#111827;border-radius:18px;padding:16px 20px;text-align:center;font-size:24px;font-weight:900;">
  جرّب أول عادة <span style="color:#ff006e;">بكرة الصبح!</span>
</div></body></html>""",

    "flow-images-ken-burns": COMMON_HEAD + """<body style="background:linear-gradient(170deg,#0f172a 0%,#1e293b 50%,#090d16 100%);color:#fff;padding:28px;display:flex;flex-direction:column;justify-content:space-between;">
<div style="background:rgba(15,23,42,0.92);border:2px solid #38bdf8;border-radius:18px;padding:16px 20px;text-align:center;">
  <div style="font-size:14px;color:#38bdf8;font-weight:800;">🎨 GOOGLE FLOW IMAGES + KEN BURNS</div>
  <div style="font-size:27px;font-weight:900;margin-top:4px;">صور Google Flow 9:16 متحركة</div>
</div>
<div style="border:2px solid rgba(56,189,248,0.45);border-radius:22px;padding:32px 20px;text-align:center;background:radial-gradient(circle,#1e3a5f 0%,#0b1120 80%);">
  <div style="font-size:80px;">🏛️</div>
  <div style="font-size:21px;font-weight:800;color:#7dd3fc;margin-top:8px;">5 مشاهد Flow 9:16 + Zoom/Pan</div>
  <div style="font-size:15px;color:#cbd5e1;margin-top:4px;">visuals.mp4 (30fps) + كابشن عربي</div>
</div>
<div style="background:rgba(10,12,18,0.85);border:1.5px solid rgba(255,255,255,0.16);border-radius:16px;padding:16px 20px;text-align:center;font-size:24px;font-weight:800;">
  صور عالية الجودة من Flow بدون استهلاك حصة الفيديو
</div></body></html>""",
}

for name, html in TEMPLATES.items():
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(html)
        html_path = f.name
    out_png = os.path.join(OUT_DIR, f"{name}.png")
    subprocess.run([
        CHROME, "--headless", "--disable-gpu", "--no-sandbox",
        f"--screenshot={out_png}", "--window-size=540,960",
        "--hide-scrollbars", f"file://{html_path}"
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.unlink(html_path)
    print("Rendered:", out_png)
