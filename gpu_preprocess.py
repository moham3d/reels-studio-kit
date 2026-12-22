"""GPU preprocessing orchestrator for the serialized `gpu` queue lane.

Runs subprocess-isolated CUDA workers (Depth Anything V2 Small/Base, BiRefNet cutout,
LaMa hole inpainting, 2.5D depth-sliced parallax, and RIFE/MCI frame interpolation)
under `job_queue.acquire_gpu_vram_lock()` so 100% of VRAM is freed on process exit
and jobs never collide with local CUDA Whisper or Flow CDP.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
from typing import Any, Callable, Dict, Optional

import job_queue

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKERS_DIR = os.path.join(BASE_DIR, "gpu_workers")
DEFAULT_GPU_PYTHON = os.path.join(BASE_DIR, ".venv-gpu", "bin", "python")
FALLBACK_GPU_PYTHON = "/home/mohamed/vram-gateway/.venv/bin/python"


class GpuPreprocessError(RuntimeError):
    """Raised when a GPU preprocessing worker fails."""


def resolve_gpu_python() -> str:
    """Return the configured Python interpreter with CUDA PyTorch + ML libs."""
    env_py = os.environ.get("REELS_GPU_PYTHON", "").strip()
    if env_py and os.path.isfile(env_py):
        return env_py
    if os.path.isfile(DEFAULT_GPU_PYTHON):
        return DEFAULT_GPU_PYTHON
    if os.path.isfile(FALLBACK_GPU_PYTHON):
        return FALLBACK_GPU_PYTHON
    raise GpuPreprocessError(
        f"GPU Python runtime not found at '{DEFAULT_GPU_PYTHON}'. "
        "Run `.venv-gpu` setup or set REELS_GPU_PYTHON."
    )


def _file_sig(path: str) -> str:
    st = os.stat(path)
    return f"{os.path.abspath(path)}:{st.st_size}:{int(st.st_mtime_ns)}"


def _cache_key(prefix: str, inputs: list[str], params: Dict[str, Any]) -> str:
    h = hashlib.sha256()
    h.update(prefix.encode("utf-8"))
    for p in inputs:
        h.update(_file_sig(p).encode("utf-8"))
    h.update(json.dumps(params, sort_keys=True).encode("utf-8"))
    return h.hexdigest()[:12]


def get_gpu_capabilities() -> Dict[str, Any]:
    """Probe local GPU runtime availability without allocating CUDA tensors."""
    py_bin = None
    try:
        py_bin = resolve_gpu_python()
    except GpuPreprocessError:
        pass

    gpu_name = ""
    vram_total_mib = 0
    vram_free_mib = 0
    if shutil.which("nvidia-smi"):
        try:
            res = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.free",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0 and res.stdout.strip():
                parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
                if len(parts) >= 3:
                    gpu_name = parts[0]
                    vram_total_mib = int(parts[1])
                    vram_free_mib = int(parts[2])
        except Exception:
            pass

    return {
        "available": bool(py_bin),
        "gpu_python": py_bin or "",
        "gpu_name": gpu_name,
        "vram_total_mib": vram_total_mib,
        "vram_free_mib": vram_free_mib,
        "rife_ncnn_vulkan": bool(
            os.environ.get("RIFE_NCNN_BIN") or shutil.which("rife-ncnn-vulkan")
        ),
        "workers": {
            "depth": os.path.isfile(os.path.join(WORKERS_DIR, "depth_worker.py")),
            "cutout": os.path.isfile(os.path.join(WORKERS_DIR, "cutout_worker.py")),
            "lama": os.path.isfile(os.path.join(WORKERS_DIR, "lama_worker.py")),
            "parallax": os.path.isfile(os.path.join(WORKERS_DIR, "parallax_worker.py")),
            "rife": os.path.isfile(os.path.join(WORKERS_DIR, "rife_worker.py")),
            "paper": os.path.isfile(os.path.join(WORKERS_DIR, "paper_worker.py")),
        },
    }


async def _run_worker(
    worker_script: str,
    args: list[str],
    *,
    job_id: Optional[str] = None,
    timeout_sec: int = 300,
    use_vram_lock: bool = True,
) -> Dict[str, Any]:
    py_bin = resolve_gpu_python()
    script_path = os.path.join(WORKERS_DIR, worker_script)
    if not os.path.isfile(script_path):
        raise GpuPreprocessError(f"Worker script missing: {script_path}")

    async def _exec() -> Dict[str, Any]:
        proc = await asyncio.create_subprocess_exec(
            py_bin,
            script_path,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        if job_id:
            job_queue.queue.attach_process(job_id, proc)
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            try:
                proc.terminate()
            except Exception:
                pass
            raise GpuPreprocessError(f"{worker_script} timed out after {timeout_sec}s")
        finally:
            if job_id:
                job_queue.queue.detach_process(job_id)

        out_txt = stdout_b.decode("utf-8", errors="replace").strip()
        err_txt = stderr_b.decode("utf-8", errors="replace").strip()

        # Parse last JSON line printed by worker
        payload: Optional[Dict[str, Any]] = None
        for line in reversed(out_txt.splitlines()):
            s = line.strip()
            if s.startswith("{") and s.endswith("}"):
                try:
                    payload = json.loads(s)
                    break
                except Exception:
                    continue

        if proc.returncode != 0 or not payload or not payload.get("ok"):
            detail = (payload or {}).get("error") or err_txt[-500:] or out_txt[-300:] or f"rc={proc.returncode}"
            raise GpuPreprocessError(f"{worker_script} failed: {detail}")
        return payload

    if use_vram_lock:
        async with job_queue.acquire_gpu_vram_lock():
            return await _exec()
    return await _exec()


async def run_cutout_pipeline(
    image_path: str,
    out_dir: str,
    *,
    stem: str = "scene",
    cutout_model: str = "birefnet-general-lite",
    inpaint_bg: bool = True,
    dilate_px: int = 14,
    job_id: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Extract foreground RGBA cutout (BiRefNet) and optionally LaMa-inpaint background."""
    if not os.path.isfile(image_path):
        raise FileNotFoundError(f"Scene image not found: {image_path}")
    os.makedirs(out_dir, exist_ok=True)

    fg_out = os.path.join(out_dir, f"{stem}_fg.png")
    mask_out = os.path.join(out_dir, f"{stem}_mask.png")
    bg_out = os.path.join(out_dir, f"{stem}_bg_inpainted.png")

    if on_progress:
        on_progress(15, "cutout", "Extracting foreground cutout (BiRefNet)…")
    cutout_res = await _run_worker(
        "cutout_worker.py",
        ["--input", image_path, "--fg-out", fg_out, "--mask-out", mask_out, "--model", cutout_model],
        job_id=job_id,
    )

    lama_res: Optional[Dict[str, Any]] = None
    if inpaint_bg:
        if on_progress:
            on_progress(60, "inpaint", "Inpainting occluded background (LaMa)…")
        lama_res = await _run_worker(
            "lama_worker.py",
            ["--input", image_path, "--mask", mask_out, "--output", bg_out, "--dilate-px", str(int(dilate_px))],
            job_id=job_id,
        )

    if on_progress:
        on_progress(100, "done", "Cutout & inpainting complete")
    return {
        "ok": True,
        "fg_path": fg_out,
        "mask_path": mask_out,
        "bg_inpainted_path": bg_out if inpaint_bg else "",
        "cutout": cutout_res,
        "lama": lama_res,
    }


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _depth_cache_path(image_path: str, depth_model: str, cache_dir: Optional[str] = None) -> str:
    img_hash = _file_sha256(image_path)[:16]
    root = cache_dir or os.path.join(BASE_DIR, "data", "depth_cache")
    os.makedirs(root, exist_ok=True)
    safe_model = str(depth_model or "small").strip().lower().replace("/", "_")
    return os.path.join(root, f"{img_hash}_{safe_model}.png")


async def run_parallax_pipeline(
    image_path: str,
    work_dir: str,
    out_mp4: str,
    *,
    stem: str = "scene",
    depth_model: str = "small",
    use_cutout_lama: bool = True,
    cutout_model: str = "birefnet-general-lite",
    duration_sec: float = 4.0,
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
    motion: str = "dolly-pan",
    strength: float = 1.0,
    job_id: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Run Depth Anything V2 + optional BiRefNet/LaMa -> 2.5D parallax MP4 clip.

    Depth maps are cached globally by image content SHA-256 + depth_model so tweaking
    parallax direction/strength/focus never re-runs depth estimation.
    """
    if not os.path.isfile(image_path):
        raise FileNotFoundError(f"Scene image not found: {image_path}")
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)

    depth_path = os.path.join(work_dir, f"{stem}_depth.png")
    cached_depth = _depth_cache_path(image_path, depth_model)
    depth_cache_hit = False
    fg_path = ""
    bg_path = ""

    if os.path.isfile(cached_depth) and os.path.getsize(cached_depth) > 0:
        shutil.copy2(cached_depth, depth_path)
        depth_cache_hit = True
        depth_res: Dict[str, Any] = {"ok": True, "cache_hit": True, "output": depth_path, "cache_path": cached_depth}
        if on_progress:
            on_progress(20, "depth", f"Depth map cache hit ({os.path.basename(cached_depth)})")
    else:
        if on_progress:
            on_progress(10, "depth", f"Estimating depth map (Depth Anything V2 {depth_model})…")
        depth_res = await _run_worker(
            "depth_worker.py",
            ["--input", image_path, "--output", depth_path, "--model", depth_model],
            job_id=job_id,
        )
        depth_res["cache_hit"] = False
        if os.path.isfile(depth_path) and os.path.getsize(depth_path) > 0:
            try:
                shutil.copy2(depth_path, cached_depth)
                depth_res["cache_path"] = cached_depth
            except OSError:
                pass

    cutout_info: Optional[Dict[str, Any]] = None
    if use_cutout_lama:
        cutout_info = await run_cutout_pipeline(
            image_path,
            work_dir,
            stem=stem,
            cutout_model=cutout_model,
            inpaint_bg=True,
            job_id=job_id,
            on_progress=lambda p, st, msg: on_progress(25 + int(p * 0.45), st, msg) if on_progress else None,
        )
        fg_path = cutout_info["fg_path"]
        bg_path = cutout_info["bg_inpainted_path"]

    if on_progress:
        on_progress(75, "parallax", f"Rendering 2.5D parallax clip ({motion}, {duration_sec:.1f}s)…")
    par_args = [
        "--image", image_path,
        "--depth", depth_path,
        "--output", out_mp4,
        "--duration", str(float(duration_sec)),
        "--fps", str(int(fps)),
        "--width", str(int(width)),
        "--height", str(int(height)),
        "--motion", motion,
        "--strength", str(float(strength)),
    ]
    if bg_path:
        par_args.extend(["--bg", bg_path])
    if fg_path:
        par_args.extend(["--fg", fg_path])

    parallax_res = await _run_worker(
        "parallax_worker.py",
        par_args,
        job_id=job_id,
        use_vram_lock=False,  # CPU OpenCV + FFmpeg encode
    )

    if on_progress:
        on_progress(100, "done", "2.5D parallax clip ready")
    return {
        "ok": True,
        "output_mp4": os.path.abspath(out_mp4),
        "depth_path": depth_path,
        "depth_cache_hit": depth_cache_hit,
        "fg_path": fg_path,
        "bg_inpainted_path": bg_path,
        "depth": depth_res,
        "cutout": cutout_info,
        "parallax": parallax_res,
    }


async def run_interpolate_pipeline(
    video_path: str,
    out_mp4: str,
    *,
    target_fps: int = 60,
    job_id: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Interpolate a 3-4s video clip smoothly to target_fps (30 or 60)."""
    if not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video clip not found: {video_path}")
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    if on_progress:
        on_progress(20, "interpolate", f"Interpolating clip to {target_fps} fps…")
    res = await _run_worker(
        "rife_worker.py",
        ["--input", video_path, "--output", out_mp4, "--target-fps", str(int(target_fps))],
        job_id=job_id,
    )
    if on_progress:
        on_progress(100, "done", f"Interpolated clip ready ({target_fps} fps)")
    return res


async def run_paper_pipeline(
    plate_path: str,
    crease_path: str,
    out_mp4: str,
    *,
    duration_sec: float = 2.0,
    fps: int = 30,
    strength: float = 30.0,
    decay: str = "easeOutCubic",
    light: Optional[Dict[str, Any]] = None,
    resolution: str = "1080x1920",
    job_id: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Warp a still plate along a crease normal map and relight with Lambert shading -> MP4."""
    if not os.path.isfile(plate_path):
        raise FileNotFoundError(f"Plate image not found: {plate_path}")
    if not os.path.isfile(crease_path):
        raise FileNotFoundError(f"Crease image not found: {crease_path}")
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    lt = light if isinstance(light, dict) else {}
    azimuth = float(lt.get("azimuth", 315.0))
    elevation = float(lt.get("elevation", 35.0))
    intensity = float(lt.get("intensity", 0.85))
    if on_progress:
        on_progress(15, "paper", f"Rendering paper unfold clip ({duration_sec:.1f}s, strength={strength})…")
    res = await _run_worker(
        "paper_worker.py",
        [
            "--plate", plate_path,
            "--crease", crease_path,
            "--output", out_mp4,
            "--duration", str(float(duration_sec)),
            "--fps", str(int(fps)),
            "--strength", str(float(strength)),
            "--decay", str(decay or "easeOutCubic"),
            "--azimuth", str(azimuth),
            "--elevation", str(elevation),
            "--intensity", str(intensity),
            "--resolution", str(resolution or "1080x1920"),
        ],
        job_id=job_id,
    )
    if on_progress:
        on_progress(100, "done", "Paper unfold clip ready")
    return res
