#!/usr/bin/env python3
"""
Generate 9:16 (1080x1920) Arabic Shorts/Reels cover thumbnail matching the
cinematic gold-gradient bold Arabic text style.

Usage:
  python3 make_reel_thumb.py <bg_image> <line1> <line2> <output_jpg>
"""
import base64
import html
import os
import subprocess
import sys
import tempfile


def main():
    if len(sys.argv) < 5:
        print("Usage: make_reel_thumb.py <bg_image> <line1> <line2> <output_jpg>")
        sys.exit(1)

    bg_path, line1, line2, out_path = sys.argv[1:5]
    size_arg = sys.argv[5] if len(sys.argv) > 5 else "1080x1920"
    try:
        w_str, h_str = size_arg.lower().split("x", 1)
        width, height = int(w_str), int(h_str)
    except Exception:
        width, height = 1080, 1920
    is_wide = width > height
    top_pos = 140 if is_wide else 300
    glow_top = 100 if is_wide else 260
    font_size = 96 if is_wide else 112
    stroke_w = 18 if is_wide else 20
    with open(bg_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    ext = os.path.splitext(bg_path)[1].lower().lstrip(".") or "jpeg"
    if ext == "jpg":
        ext = "jpeg"

    l1 = html.escape(line1)
    l2 = html.escape(line2)

    doc = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<style>
  @import url('https://fonts.googleapis.com/css2?family=Cairo:wght@900&display=swap');
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {width}px; height: {height}px; overflow: hidden;
    background: #07090f;
    font-family: 'Cairo', 'Noto Sans Arabic', sans-serif;
  }}
  .canvas {{
    position: relative; width: {width}px; height: {height}px;
    background-image: url('data:image/{ext};base64,{b64}');
    background-size: cover; background-position: center;
  }}
  .top-vignette {{
    position: absolute; inset: 0;
    background: linear-gradient(180deg,
      rgba(5, 7, 14, 0.55) 0%,
      rgba(5, 7, 14, 0.20) 38%,
      rgba(5, 7, 14, 0.00) 58%);
  }}
  .glow {{
    position: absolute; top: {glow_top}px; left: 50%; transform: translateX(-50%);
    width: {int(width * 0.76)}px; height: {int(height * 0.22)}px;
    background: radial-gradient(ellipse at center, rgba(251, 191, 36, 0.28) 0%, rgba(234, 88, 12, 0.08) 45%, transparent 72%);
    pointer-events: none;
  }}
  .title-wrap {{
    position: absolute; top: {top_pos}px; left: 44px; right: 44px;
    display: flex; flex-direction: column; align-items: center; gap: 6px;
    text-align: center; direction: rtl;
  }}
  .line {{
    position: relative;
    font-size: {font_size}px; font-weight: 900; line-height: 1.18;
    letter-spacing: -0.5px;
    white-space: nowrap;
  }}
  .line-shadow {{
    color: transparent;
    -webkit-text-stroke: {stroke_w}px #160c04;
    text-shadow: 0 12px 28px rgba(0, 0, 0, 0.92), 0 0 42px rgba(245, 158, 11, 0.55);
  }}
  .line-fill {{
    position: absolute; inset: 0;
    background: linear-gradient(180deg, #fffbeb 0%, #fde047 45%, #f59e0b 80%, #ea580c 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="top-vignette"></div>
    <div class="glow"></div>
    <div class="title-wrap">
      <div class="line"><span class="line-shadow">{l1}</span><span class="line-fill">{l1}</span></div>
      <div class="line"><span class="line-shadow">{l2}</span><span class="line-fill">{l2}</span></div>
    </div>
  </div>
  <script>
    (function () {{
      const wrap = document.querySelector('.title-wrap');
      if (!wrap) return;
      const maxW = wrap.clientWidth - 16;
      document.querySelectorAll('.line').forEach((el) => {{
        let fs = parseFloat(getComputedStyle(el).fontSize) || {font_size};
        while (el.scrollWidth > maxW && fs > 44) {{
          fs -= 4;
          el.style.fontSize = fs + 'px';
        }}
        if (el.scrollWidth > maxW) {{
          el.style.whiteSpace = 'normal';
        }}
      }});
    }})();
  </script>
</body>
</html>"""

    with tempfile.TemporaryDirectory() as tmp:
        html_file = os.path.join(tmp, "thumb.html")
        png_file = os.path.join(tmp, "thumb.png")
        with open(html_file, "w", encoding="utf-8") as f:
            f.write(doc)
        subprocess.run(
            [
                "/opt/google/chrome/chrome",
                "--headless",
                "--disable-gpu",
                "--no-sandbox",
                f"--window-size={width},{height}",
                "--hide-scrollbars",
                "--virtual-time-budget=3000",
                f"--screenshot={png_file}",
                f"file://{html_file}",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-i", png_file, "-q:v", "2", out_path],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    print(f"Saved {width}x{height} thumbnail: {out_path}")


if __name__ == "__main__":
    main()
