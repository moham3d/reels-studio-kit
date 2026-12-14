#!/usr/bin/env python3
"""Frame interpolation worker for smoothing 3-4s flow-videos clips to 30 or 60 fps.

Uses `rife-ncnn-vulkan` when available on PATH (or `RIFE_NCNN_BIN`), and falls back
cleanly to FFmpeg motion-compensated `minterpolate` (`mi_mode=mci:mc_mode=aobmc`)
so video smoothing works reliably in all environments.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile


def _probe_video(path: str) -> dict:
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    res = subprocess.run(
        [
            ffprobe, "-v", "quiet",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate,nb_frames:format=duration",
            "-of", "json",
            path,
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if res.returncode != 0:
        return {}
    return json.loads(res.stdout or "{}")


def _run_rife_ncnn(rife_bin: str, inp: str, out: str, target_fps: int) -> None:
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    tmp_dir = tempfile.mkdtemp(prefix="rife_interp_")
    in_dir = os.path.join(tmp_dir, "in")
    out_dir = os.path.join(tmp_dir, "out")
    os.makedirs(in_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    try:
        subprocess.run(
            [ffmpeg, "-y", "-i", inp, os.path.join(in_dir, "frame_%06d.png")],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [rife_bin, "-i", in_dir, "-o", out_dir, "-m", "rife-v4.6"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                ffmpeg, "-y",
                "-framerate", str(target_fps),
                "-i", os.path.join(out_dir, "%08d.png"),
                "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                out,
            ],
            check=True,
            capture_output=True,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _run_ffmpeg_mci(inp: str, out: str, target_fps: int) -> None:
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    vf = f"minterpolate=fps={target_fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    subprocess.run(
        [
            ffmpeg, "-y", "-i", inp,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart",
            out,
        ],
        check=True,
        capture_output=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="RIFE / motion-compensated frame interpolator")
    parser.add_argument("--input", required=True, help="Input video clip path")
    parser.add_argument("--output", required=True, help="Output interpolated MP4 path")
    parser.add_argument("--target-fps", type=int, default=60)
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        print(json.dumps({"ok": False, "error": f"Input video not found: {args.input}"}))
        return 1

    target_fps = max(24, min(120, int(args.target_fps)))
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    tmp_out = f"{args.output}.tmp.mp4"

    rife_bin = os.environ.get("RIFE_NCNN_BIN", "").strip() or shutil.which("rife-ncnn-vulkan") or ""
    engine = "ffmpeg-mci"
    try:
        if rife_bin and os.path.isfile(rife_bin):
            _run_rife_ncnn(rife_bin, args.input, tmp_out, target_fps)
            engine = "rife-ncnn-vulkan"
        else:
            _run_ffmpeg_mci(args.input, tmp_out, target_fps)
        os.replace(tmp_out, args.output)
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr)
        print(json.dumps({"ok": False, "error": f"Interpolation failed ({engine}): {err[-400:]}"}))
        return 1
    finally:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass

    probe = _probe_video(args.output)
    stream = (probe.get("streams") or [{}])[0]
    fmt = probe.get("format") or {}
    print(
        json.dumps(
            {
                "ok": True,
                "engine": engine,
                "output": os.path.abspath(args.output),
                "target_fps": target_fps,
                "r_frame_rate": stream.get("r_frame_rate", ""),
                "duration_sec": round(float(fmt.get("duration") or 0.0), 3),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
