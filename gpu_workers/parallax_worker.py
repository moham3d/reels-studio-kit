#!/usr/bin/env python3
"""2.5D Depth-Sliced Parallax Renderer.

Composites an inpainted background plate + depth-warped displacement + foreground RGBA cutout
into a smooth 1080x1920 (or 1920x1080) 30fps MP4 clip, replacing flat Ken Burns with
genuine multi-plane parallax motion.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys

import cv2
import numpy as np
from PIL import Image


def _fit_cover(arr: np.ndarray, tw: int, th: int) -> np.ndarray:
    h, w = arr.shape[:2]
    scale = max(tw / w, th / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
    resized = cv2.resize(arr, (nw, nh), interpolation=interp)
    x0 = max(0, (nw - tw) // 2)
    y0 = max(0, (nh - th) // 2)
    return resized[y0 : y0 + th, x0 : x0 + tw]


def _has_nvenc(ffmpeg: str) -> bool:
    try:
        res = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=3)
        return "h264_nvenc" in (res.stdout or "")
    except Exception:
        return False


def _encode_ffmpeg(
    out_path: str,
    width: int,
    height: int,
    fps: int,
) -> subprocess.Popen:
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    enc_args = (
        ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "19"]
        if _has_nvenc(ffmpeg)
        else ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]
    )
    cmd = [
        ffmpeg,
        "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "bgr24",
        "-s", f"{width}x{height}",
        "-r", str(fps),
        "-i", "-",
        *enc_args,
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        out_path,
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def main() -> int:
    parser = argparse.ArgumentParser(description="2.5D depth-sliced parallax clip renderer")
    parser.add_argument("--image", required=True, help="Original RGB image")
    parser.add_argument("--depth", required=True, help="16-bit or 8-bit depth map PNG")
    parser.add_argument("--bg", default="", help="Optional LaMa-inpainted background PNG")
    parser.add_argument("--fg", default="", help="Optional BiRefNet RGBA foreground PNG")
    parser.add_argument("--output", required=True, help="Output MP4 path")
    parser.add_argument("--duration", type=float, default=4.0)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--width", type=int, default=1080)
    parser.add_argument("--height", type=int, default=1920)
    parser.add_argument(
        "--motion",
        default="dolly-pan",
        choices=["dolly-pan", "orbit", "zoom-in", "vertical-drift"],
    )
    parser.add_argument("--strength", type=float, default=1.0, help="Parallax displacement multiplier")
    args = parser.parse_args()

    w, h = int(args.width), int(args.height)
    fps = max(12, int(args.fps))
    total_frames = max(2, int(round(max(0.5, args.duration) * fps)))

    orig_rgb = np.array(Image.open(args.image).convert("RGB"))
    orig_bgr = _fit_cover(cv2.cvtColor(orig_rgb, cv2.COLOR_RGB2BGR), w, h)

    bg_bgr = orig_bgr
    if args.bg and os.path.isfile(args.bg):
        bg_rgb = np.array(Image.open(args.bg).convert("RGB"))
        bg_bgr = _fit_cover(cv2.cvtColor(bg_rgb, cv2.COLOR_RGB2BGR), w, h)

    fg_bgr = None
    fg_alpha = None
    if args.fg and os.path.isfile(args.fg):
        fg_rgba = _fit_cover(np.array(Image.open(args.fg).convert("RGBA")), w, h)
        fg_bgr = cv2.cvtColor(fg_rgba[:, :, :3], cv2.COLOR_RGB2BGR).astype(np.float32)
        fg_alpha = (fg_rgba[:, :, 3:4].astype(np.float32) / 255.0)

    depth_raw = cv2.imread(args.depth, cv2.IMREAD_UNCHANGED)
    if depth_raw is None:
        print(json.dumps({"ok": False, "error": f"Failed to read depth map: {args.depth}"}))
        return 1
    if depth_raw.ndim == 3:
        depth_raw = depth_raw[:, :, 0]
    depth_f = depth_raw.astype(np.float32)
    if depth_f.max() > 1.0:
        depth_f /= 65535.0 if depth_raw.dtype == np.uint16 else 255.0
    depth_f = _fit_cover(depth_f, w, h)
    # Smooth depth slightly to prevent jagged warp seams
    depth_f = cv2.GaussianBlur(depth_f, (15, 15), 0)

    # Precompute normalized base coordinate grids
    grid_y, grid_x = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w * 0.5, h * 0.5

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    tmp_out = f"{args.output}.tmp.mp4"
    proc = _encode_ffmpeg(tmp_out, w, h, fps)

    max_shift_x = w * 0.024 * args.strength
    max_shift_y = h * 0.014 * args.strength

    try:
        for i in range(total_frames):
            t = i / max(1, total_frames - 1)
            # Smooth ease-in-out progress
            eased = 0.5 - 0.5 * math.cos(math.pi * t)

            if args.motion == "orbit":
                ang = t * math.pi * 2.0
                cam_x = math.sin(ang) * 0.85
                cam_y = math.cos(ang) * 0.45
                zoom = 1.04 + 0.03 * math.sin(math.pi * t)
            elif args.motion == "zoom-in":
                cam_x = (eased - 0.5) * 0.3
                cam_y = (eased - 0.5) * 0.2
                zoom = 1.03 + 0.08 * eased
            elif args.motion == "vertical-drift":
                cam_x = math.sin(t * math.pi) * 0.25
                cam_y = (eased - 0.5) * 1.4
                zoom = 1.04 + 0.04 * eased
            else:
                # dolly-pan: smooth horizontal drift + gentle dolly-in
                cam_x = (eased - 0.5) * 1.6
                cam_y = math.sin(t * math.pi) * 0.35
                zoom = 1.04 + 0.06 * eased

            # Background depth-warped remap (subtle zoom so edges never expose border)
            inv_z = 1.0 / zoom
            disp_x = (depth_f - 0.35) * cam_x * max_shift_x
            disp_y = (depth_f - 0.35) * cam_y * max_shift_y
            map_x = (grid_x - cx) * inv_z + cx - disp_x
            map_y = (grid_y - cy) * inv_z + cy - disp_y

            frame = cv2.remap(
                bg_bgr,
                map_x,
                map_y,
                interpolation=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REFLECT_101,
            )

            # Composite foreground cutout with amplified parallax offset & scale
            if fg_bgr is not None and fg_alpha is not None:
                fg_zoom = zoom * 1.025
                fg_inv_z = 1.0 / fg_zoom
                fg_dx = cam_x * max_shift_x * 1.45
                fg_dy = cam_y * max_shift_y * 1.35
                fmap_x = (grid_x - cx) * fg_inv_z + cx - fg_dx
                fmap_y = (grid_y - cy) * fg_inv_z + cy - fg_dy

                fg_warped = cv2.remap(
                    fg_bgr,
                    fmap_x,
                    fmap_y,
                    interpolation=cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT,
                    borderValue=(0, 0, 0),
                )
                a_warped = cv2.remap(
                    fg_alpha,
                    fmap_x,
                    fmap_y,
                    interpolation=cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT,
                    borderValue=0,
                )
                if a_warped.ndim == 2:
                    a_warped = a_warped[:, :, None]
                frame = np.clip(
                    frame.astype(np.float32) * (1.0 - a_warped) + fg_warped * a_warped,
                    0,
                    255,
                ).astype(np.uint8)

            assert proc.stdin is not None
            proc.stdin.write(frame.tobytes())

        assert proc.stdin is not None
        proc.stdin.close()
        stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0 or not os.path.isfile(tmp_out):
            print(json.dumps({"ok": False, "error": f"FFmpeg encode failed (rc={rc}): {stderr[-400:]}"}))
            return 1
        os.replace(tmp_out, args.output)
    finally:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass

    print(
        json.dumps(
            {
                "ok": True,
                "output": os.path.abspath(args.output),
                "width": w,
                "height": h,
                "fps": fps,
                "frames": total_frames,
                "duration_sec": round(total_frames / fps, 3),
                "motion": args.motion,
                "layered_cutout": fg_bgr is not None,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
