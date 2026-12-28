#!/usr/bin/env python3
"""GPU worker: paper crumple displacement + Lambert relighting -> MP4 clip.

Reads a still plate and a crease photo (mid-grey paper with raking light),
builds a normal map from the crease image once, warps the plate along the
normals with a decaying amplitude, relights with a fixed Lambert key light,
and encodes via FFmpeg (h264_nvenc when available, libx264 fallback).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from typing import Tuple

import numpy as np
from PIL import Image


def _parse_resolution(res_str: str) -> Tuple[int, int]:
    parts = str(res_str or "1080x1920").lower().split("x")
    if len(parts) != 2:
        raise ValueError(f"Invalid resolution '{res_str}', expected WxH")
    w, h = int(parts[0].strip()), int(parts[1].strip())
    if w < 16 or h < 16:
        raise ValueError(f"Resolution too small: {w}x{h}")
    return w - (w % 2), h - (h % 2)


def _decay(name: str, t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    if name == "linear":
        return 1.0 - t
    if name == "easeOutQuad":
        return (1.0 - t) ** 2
    if name == "easeInOutCubic":
        if t < 0.5:
            return 1.0 - 4.0 * (t ** 3)
        return 0.5 * ((-2.0 * t + 2.0) ** 3)
    # Default: easeOutCubic
    return (1.0 - t) ** 3


def _cover_resize(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    src_w, src_h = img.size
    if src_w == target_w and src_h == target_h:
        return img
    scale = max(target_w / max(1, src_w), target_h / max(1, src_h))
    new_w = max(target_w, int(round(src_w * scale)))
    new_h = max(target_h, int(round(src_h * scale)))
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return resized.crop((left, top, left + target_w, top + target_h))


def _light_vector(azimuth_deg: float, elevation_deg: float) -> Tuple[float, float, float]:
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    lx = math.cos(el) * math.cos(az)
    ly = math.cos(el) * math.sin(az)
    lz = math.sin(el)
    norm = math.sqrt(lx * lx + ly * ly + lz * lz) or 1.0
    return (lx / norm, ly / norm, lz / norm)


def _open_ffmpeg(out_mp4: str, width: int, height: int, fps: int) -> subprocess.Popen:
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    # Try NVENC first; fall back to libx264 if NVENC is unavailable.
    cmd_nvenc = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps),
        "-i", "-",
        "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        out_mp4,
    ]
    try:
        probe = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=5,
        )
        has_nvenc = probe.returncode == 0 and "h264_nvenc" in (probe.stdout or "")
    except Exception:
        has_nvenc = False

    if has_nvenc:
        return subprocess.Popen(cmd_nvenc, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

    cmd_x264 = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps),
        "-i", "-",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        out_mp4,
    ]
    return subprocess.Popen(cmd_x264, stdin=subprocess.PIPE, stderr=subprocess.PIPE)


def _render_paper_torch(
    plate_np: np.ndarray,
    crease_np: np.ndarray,
    out_mp4: str,
    *,
    width: int,
    height: int,
    fps: int,
    duration_sec: float,
    strength: float,
    decay_name: str,
    azimuth: float,
    elevation: float,
    intensity: float,
) -> dict:
    import torch
    import torch.nn.functional as F

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    t0 = time.monotonic()
    frames = max(2, int(round(duration_sec * fps)))

    # Plate tensor: [1, 3, H, W] in [0, 1]
    plate = torch.from_numpy(plate_np).to(device=device, dtype=torch.float32).permute(2, 0, 1).unsqueeze(0) / 255.0
    # Crease luminance: [1, 1, H, W] in [0, 1]
    gray = torch.from_numpy(crease_np).to(device=device, dtype=torch.float32).unsqueeze(0).unsqueeze(0) / 255.0

    # Mild Gaussian blur to suppress JPEG noise before gradient
    kernel_1d = torch.tensor([1.0, 4.0, 6.0, 4.0, 1.0], device=device, dtype=torch.float32) / 16.0
    k2d = (kernel_1d[:, None] * kernel_1d[None, :]).unsqueeze(0).unsqueeze(0)
    gray = F.conv2d(F.pad(gray, (2, 2, 2, 2), mode="replicate"), k2d)

    # Sobel gradients -> normal map (dx, dy, 1) normalized
    sobel_x = torch.tensor([[-1.0, 0.0, 1.0], [-2.0, 0.0, 2.0], [-1.0, 0.0, 1.0]], device=device).view(1, 1, 3, 3) * 0.25
    sobel_y = torch.tensor([[-1.0, -2.0, -1.0], [0.0, 0.0, 0.0], [1.0, 2.0, 1.0]], device=device).view(1, 1, 3, 3) * 0.25
    pad_g = F.pad(gray, (1, 1, 1, 1), mode="replicate")
    gx = F.conv2d(pad_g, sobel_x)
    gy = F.conv2d(pad_g, sobel_y)

    # Amplify normal tilt so raking-light paper creases produce clear ridges & valleys
    normal_gain = 6.0
    nx = -gx * normal_gain
    ny = -gy * normal_gain
    nz = torch.ones_like(nx)
    n_len = torch.sqrt(nx * nx + ny * ny + nz * nz).clamp_min(1e-6)
    nx, ny, nz = nx / n_len, ny / n_len, nz / n_len

    # Normalized base grid in [-1, 1]
    ys = torch.linspace(-1.0, 1.0, height, device=device)
    xs = torch.linspace(-1.0, 1.0, width, device=device)
    grid_y, grid_x = torch.meshgrid(ys, xs, indexing="ij")
    base_grid = torch.stack((grid_x, grid_y), dim=-1).unsqueeze(0)  # [1, H, W, 2]

    # Broad low-frequency fold field so sheet ridges translate visibly as paper flattens.
    macro_h = max(8, height // 16)
    macro_w = max(8, width // 16)
    macro_small = F.interpolate(gray, size=(macro_h, macro_w), mode="area")
    macro_gray = F.interpolate(macro_small, size=(height, width), mode="bilinear", align_corners=False)
    pad_m = F.pad(macro_gray, (1, 1, 1, 1), mode="replicate")
    mgx = F.conv2d(pad_m, sobel_x)
    mgy = F.conv2d(pad_m, sobel_y)
    m_scale = torch.sqrt(mgx * mgx + mgy * mgy).amax().clamp_min(1e-4)
    wx = 0.45 * nx + 0.55 * (mgx / m_scale)
    wy = 0.45 * ny + 0.55 * (mgy / m_scale)

    # Convert pixel displacement to normalized grid coordinates
    px_to_nx = 2.0 / max(1, width - 1)
    px_to_ny = 2.0 / max(1, height - 1)
    disp_x = wx.squeeze(0).squeeze(0) * px_to_nx  # [H, W]
    disp_y = wy.squeeze(0).squeeze(0) * px_to_ny  # [H, W]
    disp_grid = torch.stack((disp_x, disp_y), dim=-1).unsqueeze(0)  # [1, H, W, 2]

    lx, ly, lz = _light_vector(azimuth, elevation)
    base_dot = lz  # dot((0,0,1), L)

    # Pre-scale paper albedo slightly around 0 so relighting adds crisp paper tooth
    crease_centered = (gray - gray.mean()).clamp(-0.35, 0.35)
    # Pack rest-space crease normals and tooth together so they warp synchronously with the plate.
    crease_pack = torch.cat((nx, ny, crease_centered), dim=1)  # [1, 3, H, W]

    proc = _open_ffmpeg(out_mp4, width, height, fps)
    try:
        with torch.inference_mode():
            for i in range(frames):
                t = i / max(1, frames - 1)
                d = _decay(decay_name, t)
                if d <= 1e-6:
                    frame = plate
                else:
                    scale_px = strength * d
                    grid = base_grid + disp_grid * scale_px
                    warped = F.grid_sample(plate, grid, mode="bilinear", padding_mode="reflection", align_corners=True)
                    warped_crease = F.grid_sample(crease_pack, grid, mode="bilinear", padding_mode="reflection", align_corners=True)

                    # Dynamic normals move with the warped sheet and relax to (0, 0, 1) as d -> 0.
                    wnx = warped_crease[:, 0:1]
                    wny = warped_crease[:, 1:2]
                    wtooth = warped_crease[:, 2:3]
                    snx = wnx * d
                    sny = wny * d
                    snz = torch.ones_like(snx)
                    sl = torch.sqrt(snx * snx + sny * sny + snz * snz).clamp_min(1e-6)
                    snx, sny, snz = snx / sl, sny / sl, snz / sl

                    lambert = snx * lx + sny * ly + snz * lz
                    shade = 1.0 + intensity * (lambert - base_dot) * 1.35 + (wtooth * d * 0.25 * intensity)
                    frame = (warped * shade).clamp(0.0, 1.0)

                rgb = (frame.squeeze(0).permute(1, 2, 0).contiguous().cpu().numpy() * 255.0 + 0.5).astype(np.uint8)
                assert proc.stdin is not None
                proc.stdin.write(rgb.tobytes())
    finally:
        if proc.stdin:
            proc.stdin.close()
        stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()

    if rc != 0:
        raise RuntimeError(f"FFmpeg encode failed (rc={rc}): {stderr.strip()}")

    elapsed = round(time.monotonic() - t0, 3)
    return {
        "status": "done",
        "output": os.path.abspath(out_mp4),
        "frames": frames,
        "width": width,
        "height": height,
        "fps": fps,
        "device": str(device),
        "seconds": elapsed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Paper crumple displacement + Lambert relight worker")
    parser.add_argument("--plate", required=True)
    parser.add_argument("--crease", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--duration", type=float, default=2.0)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--strength", type=float, default=30.0)
    parser.add_argument("--decay", default="easeOutCubic")
    parser.add_argument("--azimuth", type=float, default=315.0)
    parser.add_argument("--elevation", type=float, default=35.0)
    parser.add_argument("--intensity", type=float, default=0.85)
    parser.add_argument("--resolution", default="1080x1920")
    args = parser.parse_args()

    width, height = _parse_resolution(args.resolution)
    plate_img = _cover_resize(Image.open(args.plate).convert("RGB"), width, height)
    crease_img = _cover_resize(Image.open(args.crease).convert("L"), width, height)

    plate_np = np.asarray(plate_img, dtype=np.uint8)
    crease_np = np.asarray(crease_img, dtype=np.uint8)

    result = _render_paper_torch(
        plate_np,
        crease_np,
        args.output,
        width=width,
        height=height,
        fps=max(1, int(args.fps)),
        duration_sec=max(0.1, float(args.duration)),
        strength=float(args.strength),
        decay_name=str(args.decay or "easeOutCubic"),
        azimuth=float(args.azimuth),
        elevation=float(args.elevation),
        intensity=float(args.intensity),
    )
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
