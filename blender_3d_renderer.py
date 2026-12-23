"""Reels Studio 3D Creations Lane — asset registry & headless Blender renderer.

Two-tier render architecture:
  - Fast default: Sculta -> .glb -> `chrome_lane` Three.js (`chrome_overlay_renderer`)
  - Hero opt-in:  Sculta -> .glb/.blend -> Blender 5.x headless (`EEVEE` default,
                  `CYCLES` CUDA/OptiX opt-in), scheduled on the `gpu` queue lane.

Asset layout under `libraries/models/<slug>/`:
  - manifest.json
  - <slug>.glb
  - optional <slug>.sculta / <slug>.py / <slug>.blend / preview.png
Backwards compatible with flat `libraries/models/*.glb` (e.g. `brass_astrolabe.glb`).
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import overlay_renderer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_LIB_DIR = os.path.join(BASE_DIR, "libraries", "models")
BLENDER_WORKER_SCRIPT = os.path.join(BASE_DIR, "blender_workers", "render_scene.py")

VALID_ENGINES = ("three", "blender")
VALID_BLENDER_ENGINES = ("eevee", "cycles")
VALID_STYLES = ("paper-collage-3d", "raw")
VALID_CAMERA_PRESETS = ("turntable", "orbit", "push-in", "cutaway-reveal")
VALID_OUTPUT_MODES = ("overlay", "broll")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")

PAPER_COLLAGE_PALETTE = {
    "newsprint": "#E8DEC8",
    "ink_black": "#1A1816",
    "halftone": "#8E8A82",
    "hot_red": "#D93829",
    "mustard": "#D49E2A",
}

DEFAULT_FPS = 60


class Blender3DError(RuntimeError):
    """Structured error raised by the 3D Creations Lane."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def resolve_sculta_bin() -> Optional[str]:
    """Locate the native Sculta CLI binary."""
    env_bin = os.environ.get("REELS_SCULTA_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    in_path = shutil.which("sculta")
    if in_path:
        return in_path
    home = os.path.expanduser("~")
    for cand in (
        os.path.join(home, "sculta", "target", "release", "sculta"),
        os.path.join(home, ".local", "bin", "sculta"),
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def build_sculta_model(
    code: str,
    slug: str,
    *,
    name: Optional[str] = None,
    tags: Optional[List[str]] = None,
    view: str = "iso",
    size: int = 512,
    strict: bool = True,
    register: bool = True,
    timeout_sec: int = 60,
    models_dir: str = MODELS_LIB_DIR,
) -> Dict[str, Any]:
    """Compile Sculta-Pipe code via the native `sculta` CLI into .glb + preview.png + optional manifest."""
    sculta_bin = resolve_sculta_bin()
    if not sculta_bin:
        raise Blender3DError("SCULTA_NOT_FOUND", "Sculta CLI binary not found (checked REELS_SCULTA_BIN, PATH, ~/sculta/target/release/sculta).")
    src = str(code or "").strip()
    if not src:
        raise Blender3DError("INVALID_3D_SPEC", "sculta code is required.")
    s = str(slug or "").strip().lower()
    if not _SLUG_RE.match(s):
        raise Blender3DError("INVALID_3D_SPEC", f"Invalid asset slug '{slug}'.")

    asset_dir = os.path.join(models_dir, s)
    os.makedirs(asset_dir, exist_ok=True)
    glb_path = os.path.join(asset_dir, f"{s}.glb")
    preview_path = os.path.join(asset_dir, "preview.png")
    source_path = os.path.join(asset_dir, f"{s}.sculta")
    with open(source_path, "w", encoding="utf-8") as fh:
        fh.write(src + "\n")

    cmd = [
        sculta_bin, "eval",
        "--scene",
        "--critique",
        "--strict" if strict else "--no-strict",
        "--out", glb_path,
        "--render", preview_path,
        "--view", str(view or "iso"),
        "--size", str(max(128, min(1024, int(size or 512)))),
        "-",
    ]
    try:
        proc = subprocess.run(cmd, input=src, capture_output=True, text=True, timeout=max(10, int(timeout_sec)))
    except subprocess.TimeoutExpired as exc:
        raise Blender3DError("SCULTA_TIMEOUT", f"Sculta eval exceeded {timeout_sec}s.") from exc

    if proc.returncode != 0 or not os.path.isfile(glb_path):
        tail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise Blender3DError("SCULTA_BUILD_FAILED", f"Sculta exited with code {proc.returncode}: {tail}")

    manifest = None
    if register:
        manifest = register_3d_asset(
            s,
            name=name,
            glb_path=glb_path,
            source_path=source_path,
            preview_path=preview_path if os.path.isfile(preview_path) else None,
            tags=tags or ["sculta", "procedural"],
            models_dir=models_dir,
        )
    return {
        "ok": True,
        "slug": s,
        "glb_path": glb_path,
        "source_path": source_path,
        "preview_path": preview_path if os.path.isfile(preview_path) else None,
        "manifest": manifest,
        "sculta_output": (proc.stdout or "").strip()[-1500:],
    }


def resolve_blender_bin() -> Optional[str]:
    """Locate the Blender executable without assuming ~/.local/bin is in PATH."""
    env_bin = os.environ.get("REELS_BLENDER_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    in_path = shutil.which("blender")
    if in_path:
        return in_path
    home = os.path.expanduser("~")
    candidates = [os.path.join(home, ".local", "bin", "blender")]
    candidates.extend(sorted(glob.glob(os.path.join(home, ".local", "opt", "blender", "*", "blender")), reverse=True))
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _is_within_dir(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) == os.path.realpath(root)
    except ValueError:
        return False


def list_3d_assets(models_dir: str = MODELS_LIB_DIR) -> List[Dict[str, Any]]:
    """Return all registered manifest assets AND legacy flat *.glb files."""
    if not os.path.isdir(models_dir):
        return []
    assets: List[Dict[str, Any]] = []
    for entry in sorted(os.listdir(models_dir)):
        full = os.path.join(models_dir, entry)
        if os.path.isdir(full):
            manifest_path = os.path.join(full, "manifest.json")
            if os.path.isfile(manifest_path):
                try:
                    with open(manifest_path, "r", encoding="utf-8") as fh:
                        meta = json.load(fh)
                    meta.setdefault("slug", entry)
                    meta["layout"] = "manifest"
                    meta["dir"] = full
                    assets.append(meta)
                    continue
                except Exception:
                    pass
            glb_cand = os.path.join(full, f"{entry}.glb")
            if os.path.isfile(glb_cand):
                assets.append({
                    "slug": entry,
                    "name": entry.replace("_", " ").replace("-", " ").title(),
                    "layout": "folder",
                    "files": {"glb": f"{entry}/{entry}.glb"},
                    "default_style": "paper-collage-3d",
                    "dir": full,
                })
        elif entry.lower().endswith((".glb", ".gltf")):
            slug = os.path.splitext(entry)[0]
            assets.append({
                "slug": slug,
                "name": slug.replace("_", " ").replace("-", " ").title(),
                "layout": "flat",
                "files": {"glb": entry},
                "default_style": "paper-collage-3d",
                "dir": models_dir,
            })
    return assets


def get_3d_asset(slug: str, models_dir: str = MODELS_LIB_DIR) -> Optional[Dict[str, Any]]:
    target = str(slug or "").strip()
    if not target:
        return None
    for item in list_3d_assets(models_dir=models_dir):
        if item.get("slug") == target:
            return item
    return None


def resolve_asset_model_path(ref: str, *, prefer_blend: bool = False, models_dir: str = MODELS_LIB_DIR) -> str:
    """Resolve an asset slug or path to an existing .glb/.gltf/.blend file."""
    raw = str(ref or "").strip()
    if not raw:
        raise Blender3DError("MODEL_NOT_FOUND", "model reference is empty.")

    if os.path.isabs(raw):
        cand = os.path.realpath(raw)
        if not os.path.isfile(cand):
            raise Blender3DError("MODEL_NOT_FOUND", f"Model file does not exist: {raw}")
        return cand

    # 1. Folder-based manifest asset: libraries/models/<slug>/
    asset_dir = os.path.realpath(os.path.join(models_dir, raw))
    if _is_within_dir(asset_dir, models_dir) and os.path.isdir(asset_dir):
        order = (".blend", ".glb", ".gltf") if prefer_blend else (".glb", ".gltf", ".blend")
        for ext in order:
            p = os.path.join(asset_dir, f"{raw}{ext}")
            if os.path.isfile(p):
                return p
        # Check manifest files mapping
        manifest_path = os.path.join(asset_dir, "manifest.json")
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as fh:
                    meta = json.load(fh)
                files = meta.get("files") if isinstance(meta, dict) else {}
                keys = ("blend", "glb", "gltf") if prefer_blend else ("glb", "gltf", "blend")
                for k in keys:
                    rel = files.get(k) if isinstance(files, dict) else None
                    if rel:
                        p = os.path.realpath(os.path.join(models_dir, rel))
                        if os.path.isfile(p):
                            return p
                        p2 = os.path.realpath(os.path.join(asset_dir, os.path.basename(rel)))
                        if os.path.isfile(p2):
                            return p2
            except Exception:
                pass

    # 2. Legacy flat file: libraries/models/<raw> or <raw>.glb
    for cand_name in (raw, f"{raw}.glb", f"{raw}.gltf", f"{raw}.blend"):
        cand = os.path.realpath(os.path.join(models_dir, cand_name))
        if _is_within_dir(cand, models_dir) and os.path.isfile(cand):
            return cand

    raise Blender3DError("MODEL_NOT_FOUND", f"3D asset '{raw}' not found in {models_dir}.")


def register_3d_asset(
    slug: str,
    *,
    name: Optional[str] = None,
    glb_path: Optional[str] = None,
    blend_path: Optional[str] = None,
    source_path: Optional[str] = None,
    preview_path: Optional[str] = None,
    tags: Optional[List[str]] = None,
    dimensions: Optional[Dict[str, Any]] = None,
    palette: Optional[Dict[str, str]] = None,
    license_str: str = "studio-internal",
    default_style: str = "paper-collage-3d",
    models_dir: str = MODELS_LIB_DIR,
) -> Dict[str, Any]:
    """Create or update a manifest-backed 3D asset folder under libraries/models/<slug>/."""
    s = str(slug or "").strip().lower()
    if not _SLUG_RE.match(s):
        raise Blender3DError("INVALID_3D_SPEC", f"Invalid asset slug '{slug}'. Use lowercase letters, digits, _ or -.")
    if default_style not in VALID_STYLES:
        raise Blender3DError("INVALID_3D_SPEC", f"default_style must be one of {VALID_STYLES}.")

    asset_dir = os.path.join(models_dir, s)
    os.makedirs(asset_dir, exist_ok=True)
    files: Dict[str, str] = {}

    def _copy_if(src: Optional[str], key: str, dest_name: str) -> None:
        if not src:
            return
        if not os.path.isfile(src):
            raise Blender3DError("MODEL_NOT_FOUND", f"Source file for '{key}' not found: {src}")
        dest = os.path.join(asset_dir, dest_name)
        if os.path.realpath(src) != os.path.realpath(dest):
            shutil.copy2(src, dest)
        files[key] = f"{s}/{dest_name}"

    _copy_if(glb_path, "glb", f"{s}.glb")
    _copy_if(blend_path, "blend", f"{s}.blend")
    if source_path:
        ext = os.path.splitext(source_path)[1].lower() or ".sculta"
        _copy_if(source_path, "source", f"{s}{ext}")
    _copy_if(preview_path, "preview", "preview.png")

    # Preserve existing files when updating manifest metadata only
    manifest_path = os.path.join(asset_dir, "manifest.json")
    existing: Dict[str, Any] = {}
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as fh:
                existing = json.load(fh)
        except Exception:
            existing = {}

    merged_files = dict(existing.get("files") or {})
    merged_files.update(files)

    manifest = {
        "slug": s,
        "name": (name or existing.get("name") or s.replace("_", " ").replace("-", " ").title()).strip(),
        "tags": list(tags) if tags is not None else list(existing.get("tags") or []),
        "dimensions": dict(dimensions) if dimensions is not None else dict(existing.get("dimensions") or {}),
        "palette": dict(palette) if palette is not None else dict(existing.get("palette") or PAPER_COLLAGE_PALETTE),
        "default_style": default_style,
        "license": license_str,
        "files": merged_files,
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    }
    manifest.setdefault("created_at", existing.get("created_at") or manifest["updated_at"])

    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    manifest["layout"] = "manifest"
    manifest["dir"] = asset_dir
    return manifest


def validate_3d_spec(spec: Dict[str, Any], *, models_dir: str = MODELS_LIB_DIR) -> Dict[str, Any]:
    """Validate a 3D render request spec without executing a render."""
    errors: List[Dict[str, str]] = []
    if not isinstance(spec, dict):
        return {"ok": False, "errors": [{"code": "INVALID_3D_SPEC", "message": "Spec must be a JSON object."}]}

    engine = str(spec.get("engine") or "three").strip().lower()
    if engine not in VALID_ENGINES:
        errors.append({"code": "INVALID_3D_SPEC", "message": f"engine must be one of {list(VALID_ENGINES)}."})

    blender_engine = str(spec.get("blender_engine") or "eevee").strip().lower()
    if blender_engine not in VALID_BLENDER_ENGINES:
        errors.append({"code": "INVALID_3D_SPEC", "message": f"blender_engine must be one of {list(VALID_BLENDER_ENGINES)}."})

    style = str(spec.get("style") or "paper-collage-3d").strip().lower()
    if style not in VALID_STYLES:
        errors.append({"code": "INVALID_3D_SPEC", "message": f"style must be one of {list(VALID_STYLES)}."})

    camera_preset = str(spec.get("camera_preset") or "turntable").strip().lower()
    if camera_preset not in VALID_CAMERA_PRESETS:
        errors.append({"code": "INVALID_3D_SPEC", "message": f"camera_preset must be one of {list(VALID_CAMERA_PRESETS)}."})

    output_mode = str(spec.get("output_mode") or "overlay").strip().lower()
    if output_mode not in VALID_OUTPUT_MODES:
        errors.append({"code": "INVALID_3D_SPEC", "message": f"output_mode must be one of {list(VALID_OUTPUT_MODES)}."})

    fps = spec.get("fps", DEFAULT_FPS)
    try:
        fps_i = int(fps)
        if fps_i < 12 or fps_i > 60:
            raise ValueError("fps out of range")
    except Exception:
        errors.append({"code": "INVALID_3D_SPEC", "message": "fps must be an integer between 12 and 60."})

    dur = spec.get("duration_sec", 3.0)
    try:
        dur_f = float(dur)
        if dur_f <= 0.1 or dur_f > 60.0:
            raise ValueError("duration out of range")
    except Exception:
        errors.append({"code": "INVALID_3D_SPEC", "message": "duration_sec must be between 0.1 and 60.0."})

    model_ref = str(spec.get("model") or spec.get("modelUrl") or "").strip()
    objects_raw = spec.get("objects") if isinstance(spec.get("objects"), list) else []
    has_blender_script = bool(str(spec.get("blender_script") or "").strip())
    has_sculta_code = bool(str(spec.get("sculta_code") or "").strip())
    resolved_model = None
    resolved_objects: List[Dict[str, Any]] = []

    if has_sculta_code and resolve_sculta_bin() is None:
        errors.append({"code": "SCULTA_NOT_FOUND", "message": "Sculta CLI binary not found for sculta_code compilation."})

    if objects_raw:
        for idx, obj_item in enumerate(objects_raw):
            if not isinstance(obj_item, dict) or not str(obj_item.get("model") or "").strip():
                errors.append({"code": "INVALID_3D_SPEC", "message": f"objects[{idx}].model is required."})
                continue
            try:
                mp = resolve_asset_model_path(str(obj_item["model"]), prefer_blend=(engine == "blender"), models_dir=models_dir)
                resolved_objects.append({**obj_item, "model_path": mp})
            except Blender3DError as exc:
                errors.append({"code": exc.code, "message": exc.message})
    elif model_ref:
        try:
            resolved_model = resolve_asset_model_path(model_ref, prefer_blend=(engine == "blender"), models_dir=models_dir)
        except Blender3DError as exc:
            errors.append({"code": exc.code, "message": exc.message})
    elif not has_blender_script and not has_sculta_code:
        errors.append({"code": "INVALID_3D_SPEC", "message": "Provide one of: model, objects[], sculta_code, or blender_script."})

    if (has_blender_script or objects_raw or spec.get("camera_keyframes") or spec.get("object_anim")) and engine != "blender":
        errors.append({"code": "INVALID_3D_SPEC", "message": "objects[], camera_keyframes[], object_anim[], and blender_script require engine='blender'."})

    if engine == "blender" and resolve_blender_bin() is None:
        errors.append({"code": "BLENDER_NOT_FOUND", "message": "Blender executable not found (checked REELS_BLENDER_BIN, PATH, ~/.local/bin/blender)."})

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "resolved": {
            "engine": engine,
            "blender_engine": blender_engine,
            "style": style,
            "camera_preset": camera_preset,
            "output_mode": output_mode,
            "fps": int(fps) if str(fps).isdigit() else DEFAULT_FPS,
            "model_path": resolved_model,
            "objects": resolved_objects,
            "blender_bin": resolve_blender_bin() if engine == "blender" else None,
            "sculta_bin": resolve_sculta_bin(),
        },
    }


def _classify_blender_failure(stderr: str, stdout: str, rc: int) -> Blender3DError:
    blob = f"{stderr}\n{stdout}".lower()
    if any(k in blob for k in ("out of memory", "cuda error: out of memory", "optix", "vram", "failed to allocate")):
        if "out of memory" in blob or "failed to allocate" in blob:
            return Blender3DError("BLENDER_VRAM_OOM", f"Blender ran out of GPU VRAM (exit {rc}).")
    tail = (stderr or stdout or "").strip()[-600:]
    return Blender3DError("BLENDER_RENDER_FAILED", f"Blender exited with code {rc}: {tail}")


def render_blender_scene(
    model_ref: str = "",
    out_path: str = "",
    *,
    blender_engine: str = "eevee",
    style: str = "paper-collage-3d",
    camera_preset: str = "turntable",
    camera_keyframes: Optional[List[Dict[str, Any]]] = None,
    object_anim: Optional[List[Dict[str, Any]]] = None,
    objects: Optional[List[Dict[str, Any]]] = None,
    blender_script: Optional[str] = None,
    output_mode: str = "overlay",
    width: int = 1080,
    height: int = 1920,
    fps: int = DEFAULT_FPS,
    duration_sec: float = 3.0,
    samples: Optional[int] = None,
    accent: str = "hot_red",
    timeout_sec: int = 300,
    models_dir: str = MODELS_LIB_DIR,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Render a hero 3D scene via headless Blender 5.x into .mov (alpha) or .mp4 (broll).

    Supports single `model_ref`, multi-object `objects[]`, custom `camera_keyframes[]`,
    `object_anim[]` (`location`/`rotation`/`scale`/`spin`/`explode`), and full custom
    `blender_script` (`bpy`). Fails loudly with structured Blender3DError codes.
    """
    blender_bin = resolve_blender_bin()
    if not blender_bin:
        raise Blender3DError(
            "BLENDER_NOT_FOUND",
            "Blender binary not found. Set REELS_BLENDER_BIN or install Blender at ~/.local/bin/blender.",
        )

    if not os.path.isfile(BLENDER_WORKER_SCRIPT):
        raise Blender3DError("BLENDER_RENDER_FAILED", f"Missing Blender worker script: {BLENDER_WORKER_SCRIPT}")

    resolved_objects: List[Dict[str, Any]] = []
    model_path = ""
    if objects:
        for obj_item in objects:
            mp = obj_item.get("model_path") or resolve_asset_model_path(str(obj_item.get("model") or ""), prefer_blend=True, models_dir=models_dir)
            resolved_objects.append({**obj_item, "model_path": mp})
    elif model_ref:
        model_path = resolve_asset_model_path(model_ref, prefer_blend=True, models_dir=models_dir)
    elif not (blender_script and str(blender_script).strip()):
        raise Blender3DError("INVALID_3D_SPEC", "Provide model_ref, objects[], or blender_script.")

    mode = str(output_mode or "overlay").strip().lower()
    if mode not in VALID_OUTPUT_MODES:
        raise Blender3DError("INVALID_3D_SPEC", f"output_mode must be one of {VALID_OUTPUT_MODES}.")
    transparent = mode == "overlay"
    fps_i = max(12, min(60, int(fps)))
    dur_f = max(0.2, float(duration_sec))
    out_abs = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="reels_blender_") as tmp_dir:
        frames_dir = os.path.join(tmp_dir, "frames")
        os.makedirs(frames_dir, exist_ok=True)
        spec_path = os.path.join(tmp_dir, "spec.json")
        spec_payload = {
            "model_path": model_path,
            "objects": resolved_objects,
            "frames_dir": frames_dir,
            "engine": blender_engine,
            "style": style,
            "camera_preset": camera_preset,
            "camera_keyframes": list(camera_keyframes) if camera_keyframes else None,
            "object_anim": list(object_anim) if object_anim else [],
            "blender_script": str(blender_script or ""),
            "transparent": transparent,
            "width": int(width),
            "height": int(height),
            "fps": fps_i,
            "duration_sec": dur_f,
            "samples": samples if samples is not None else (16 if blender_engine != "cycles" else 32),
            "accent": accent,
        }
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump(spec_payload, fh, indent=2)

        if on_progress:
            on_progress(10, "blender_render", f"Launching Blender ({blender_engine}, {fps_i}fps)")

        cmd = [
            blender_bin,
            "--background",
            "--factory-startup",
            "--python", BLENDER_WORKER_SCRIPT,
            "--",
            "--spec", spec_path,
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=max(30, int(timeout_sec)),
            )
        except subprocess.TimeoutExpired as exc:
            raise Blender3DError("BLENDER_TIMEOUT", f"Blender render exceeded {timeout_sec}s timeout.") from exc

        if proc.returncode != 0:
            raise _classify_blender_failure(proc.stderr or "", proc.stdout or "", proc.returncode)

        frames = sorted(f for f in os.listdir(frames_dir) if f.startswith("frame_") and f.endswith(".png"))
        if not frames:
            raise Blender3DError("BLENDER_RENDER_FAILED", "Blender produced no PNG frames.")

        if on_progress:
            on_progress(75, "encoding", f"Encoding {len(frames)} frames with FFmpeg")

        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        pattern = os.path.join(frames_dir, "frame_%04d.png")
        if transparent:
            ff_cmd = [
                ffmpeg, "-y",
                "-framerate", str(fps_i),
                "-i", pattern,
                "-c:v", "prores_ks",
                "-profile:v", "4444",
                "-pix_fmt", "yuva444p10le",
                "-vendor", "apl0",
                out_abs,
            ]
        else:
            ff_cmd = [
                ffmpeg, "-y",
                "-framerate", str(fps_i),
                "-i", pattern,
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-an",
                out_abs,
            ]
        ff = subprocess.run(ff_cmd, capture_output=True, text=True, timeout=180)
        if ff.returncode != 0 or not os.path.isfile(out_abs):
            raise Blender3DError("BLENDER_RENDER_FAILED", f"FFmpeg encode failed: {(ff.stderr or ff.stdout)[-500:]}")

    alpha_info: Optional[Dict[str, Any]] = None
    if transparent:
        alpha_info = overlay_renderer.verify_overlay_alpha(out_abs)

    if on_progress:
        on_progress(100, "done", "3D Blender render complete")

    return {
        "ok": True,
        "renderer": "blender",
        "blender_engine": blender_engine,
        "style": style,
        "camera_preset": camera_preset,
        "output_mode": mode,
        "model_path": model_path,
        "output_path": out_abs,
        "width": int(width),
        "height": int(height),
        "fps": fps_i,
        "duration_sec": dur_f,
        "frames": len(frames),
        "elapsed_sec": round(time.monotonic() - t0, 2),
        "alpha": alpha_info,
    }


def get_3d_guide() -> Dict[str, Any]:
    """Return the complete agent/developer guide for the 3D Creations Lane (Sculta + Three.js + Blender)."""
    return {
        "ok": True,
        "name": "Reels Studio 3D Creations Lane",
        "default_fps": DEFAULT_FPS,
        "blender_bin": resolve_blender_bin(),
        "endpoints": {
            "guide": "GET /reels/api/3d/guide (MCP: get_3d_guide)",
            "list_assets": "GET /reels/api/3d/assets (MCP: list_3d_assets)",
            "register_asset": "POST /reels/api/3d/assets (MCP: register_3d_asset)",
            "validate": "POST /reels/api/3d/validate (MCP: validate_3d_spec)",
            "render": "POST /reels/api/3d/render (MCP: render_3d_scene)",
        },
        "two_tier_policy": {
            "default_fast": "engine='three' -> Sculta .glb -> chrome_lane Three.js (no GPU VRAM lock, transparent ProRes 4444 .mov or VP9 .webm alpha overlay).",
            "hero_opt_in": "engine='blender' -> Sculta .glb/.blend -> Blender 5.x headless (EEVEE default, CYCLES CUDA/OptiX opt-in), queued on 'gpu' lane holding gpu_vram_lock.",
            "failure_policy": "Fail loudly with structured Blender3DError codes — never silently fall back from Blender to Three.js.",
        },
        "valid_values": {
            "engines": list(VALID_ENGINES),
            "blender_engines": list(VALID_BLENDER_ENGINES),
            "styles": list(VALID_STYLES),
            "camera_presets": list(VALID_CAMERA_PRESETS),
            "output_modes": list(VALID_OUTPUT_MODES),
            "formats": {"reel": "1080x1920 (9:16)", "long": "1920x1080 (16:9)"},
        },
        "paper_collage_palette": {
            "hex": dict(PAPER_COLLAGE_PALETTE),
            "sculta_rgb": {
                "newsprint": [0.91, 0.87, 0.78],
                "ink_black": [0.10, 0.09, 0.09],
                "halftone": [0.56, 0.54, 0.51],
                "hot_red": [0.85, 0.22, 0.16],
                "mustard": [0.83, 0.62, 0.16],
            },
            "material_rule": "Matte finish (roughness 0.88..0.94, metallic 0.0..0.12), flat documentary lighting, ink-edge outline (#1A1816).",
        },
        "asset_library": {
            "root": "libraries/models/",
            "manifest_layout": "libraries/models/<slug>/{manifest.json, <slug>.glb, optional <slug>.sculta, optional <slug>.blend, optional preview.png}",
            "legacy_flat_support": "Flat libraries/models/*.glb files (e.g. brass_astrolabe.glb) remain supported.",
        },
        "sculta_workflow": [
            "1. Author parametric geometry in Sculta-Pipe (Z-up, watertight, meters) via sculta MCP `eval` with `scene=true` and `out=['.../libraries/models/<slug>/<slug>.glb', '.../preview.png']`.",
            "2. Run `sculta.inspect(lint=true)` to check watertightness and part interpenetration warnings.",
            "3. Optional: set `BLENDER_BIN=/home/mohamed/.local/bin/blender` in the Sculta MCP env if exporting `.blend` directly from Sculta (otherwise export `.glb`; Blender imports `.glb` directly).",
            "4. Save the script as `<slug>.sculta` and register with `register_3d_asset` / `POST /reels/api/3d/assets`.",
            "5. Validate with `validate_3d_spec` / `POST /reels/api/3d/validate`.",
            "6. Render with `render_3d_scene` / `POST /reels/api/3d/render` (default `engine='three'`, 60fps overlay; opt-in `engine='blender'` for hero `broll` MP4 or alpha `.mov`).",
        ],
        "sculta_example": (
            'plinth = box(0.95, 0.95, 0.16) | bevel("top_rim", 0.025, 2) | align_z0(0.0) | mat("newsprint_stone", color=(0.91, 0.87, 0.78), roughness=0.94)\n'
            'shaft = loft([(0.16, [(-0.24,-0.24),(0.24,-0.24),(0.24,0.24),(-0.24,0.24)]), (1.85, [(-0.15,-0.15),(0.15,-0.15),(0.15,0.15),(-0.15,0.15)])]) | bevel("all", 0.012, 1) | mat("newsprint_shaft", color=(0.91, 0.87, 0.78), roughness=0.94)\n'
            'capstone = loft([(1.85, [(-0.155,-0.155),(0.155,-0.155),(0.155,0.155),(-0.155,0.155)]), (2.18, [(-0.004,-0.004),(0.004,-0.004),(0.004,0.004),(-0.004,0.004)])]) | mat("hot_red_apex", color=(0.85, 0.22, 0.16), roughness=0.88)\n'
            'plinth\nshaft\ncapstone'
        ),
        "error_codes": [
            "BLENDER_NOT_FOUND",
            "BLENDER_VRAM_OOM",
            "BLENDER_TIMEOUT",
            "BLENDER_RENDER_FAILED",
            "MODEL_NOT_FOUND",
            "INVALID_3D_SPEC",
        ],
    }
