"""
Headless bridge between Reels Studio (REST/MCP) and the modular Stickman-Studio engine.
Generates rich multi-character vector animation scenes using SceneComposer + 18 StylePacks + 25 story templates.
"""

import copy
import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional

from PIL import Image

from libraries.stickman_studio.animation.scene_composer import SceneComposer
from libraries.stickman_studio.animation.stickman import POSE_SEQUENCES
from libraries.stickman_studio.engine.scene_templates import SCENE_TEMPLATES
from libraries.stickman_studio.styles.style_packs import STYLE_PACKS

VIEDIT_PROJECTS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "viedit_projects")
)


def list_stickman_catalog() -> Dict[str, Any]:
    templates = []
    for key, tpl in SCENE_TEMPLATES.items():
        chars = tpl.get("characters") or []
        objs = tpl.get("objects") or []
        templates.append({
            "id": f"stickman-{key.lower()}",
            "template_key": key,
            "keywords": list(tpl.get("keywords") or ()),
            "background": tpl.get("background", "STAGE"),
            "camera": tpl.get("camera", "MEDIUM"),
            "emotion": tpl.get("emotion", "NEUTRAL"),
            "actions": [c.get("action") for c in chars if c.get("action")],
            "objects": [o.get("asset") for o in objs if o.get("asset")],
            "effects": list(tpl.get("effects") or []),
            "character_count": len(chars),
        })
    packs = [
        {
            "id": sp.id,
            "code": sp.code,
            "name": sp.name,
            "short_desc": sp.short_desc,
            "bg": sp.bg,
            "fg": sp.fg,
            "accent": sp.accent,
        }
        for sp in STYLE_PACKS.values()
    ]
    return {
        "templates": templates,
        "poses": sorted(POSE_SEQUENCES.keys()),
        "style_packs": packs,
    }


def _resolve_template_key(name: str) -> Optional[str]:
    clean = str(name or "").strip()
    if clean.lower().startswith("stickman-"):
        clean = clean[9:]
    up = clean.upper().replace("-", "_")
    if up in SCENE_TEMPLATES:
        return up
    return None


def render_stickman_studio_scene(
    slug: str,
    scene_id: str,
    preset_or_template: str = "HOOK_QUESTION",
    duration_sec: float = 5.0,
    *,
    style_pack: str = "parchment_ink",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    transparent: bool = False,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    params = dict(params or {})
    tkey = _resolve_template_key(preset_or_template)
    base_tpl = copy.deepcopy(SCENE_TEMPLATES[tkey]) if tkey else {
        "background": "STAGE",
        "camera": "MEDIUM",
        "emotion": "NEUTRAL",
        "transition": "FADE",
        "characters": [
            {
                "id": "PERSON_A",
                "action": str(params.get("action") or "POINT_RIGHT").upper(),
                "start_x": 0.48,
                "end_x": 0.50,
                "y": 0.62,
                "scale": 1.45,
                "facing": "right",
                "emotion": str(params.get("emotion") or "HAPPY").upper(),
                "speaking": True,
            }
        ],
        "objects": [],
        "effects": [],
    }

    if params.get("background"):
        base_tpl["background"] = str(params["background"]).upper()
    if params.get("camera"):
        base_tpl["camera"] = str(params["camera"]).upper()
    if params.get("emotion"):
        base_tpl["emotion"] = str(params["emotion"]).upper()
    if isinstance(params.get("characters"), list) and params["characters"]:
        base_tpl["characters"] = copy.deepcopy(params["characters"])
    elif params.get("action") and base_tpl.get("characters"):
        base_tpl["characters"][0]["action"] = str(params["action"]).upper()
    if isinstance(params.get("objects"), list):
        base_tpl["objects"] = copy.deepcopy(params["objects"])
    if isinstance(params.get("effects"), list):
        base_tpl["effects"] = list(params["effects"])
    base_tpl["narration"] = str(params.get("narration") or params.get("title") or scene_id)
    base_tpl["topic"] = str(params.get("topic") or slug)
    base_tpl["transparent"] = bool(transparent)

    style_id = str(params.get("style_pack") or style_pack or "parchment_ink")
    if style_id not in STYLE_PACKS:
        style_id = "parchment_ink"

    proj_dir = os.path.join(VIEDIT_PROJECTS_DIR, slug)
    work_dir = os.path.join(proj_dir, "work")
    brolls_dir = os.path.join(work_dir, "brolls")
    overlays_dir = os.path.join(work_dir, "overlays")
    os.makedirs(brolls_dir, exist_ok=True)
    os.makedirs(overlays_dir, exist_ok=True)
    top_brolls = os.path.join(proj_dir, "brolls")
    if not os.path.lexists(top_brolls):
        try:
            os.symlink("work/brolls", top_brolls)
        except OSError:
            pass

    safe_scene = "".join(c if c.isalnum() or c in ("_", "-") else "_" for c in scene_id)
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    dur = max(1.0, float(duration_sec or 5.0))

    composer = SceneComposer(style=style_id, width=int(width), height=int(height), fps=int(fps))

    if transparent:
        out_path = os.path.join(overlays_dir, f"{safe_scene}.webm")
        rel_path = f"work/overlays/{safe_scene}.webm"
        cmd = [
            ffmpeg, "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{width}x{height}", "-pix_fmt", "rgba", "-r", str(fps), "-i", "-",
            "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "1800k",
            "-auto-alt-ref", "0", out_path,
        ]
        pix_mode = "RGBA"
    else:
        out_path = os.path.join(brolls_dir, f"{safe_scene}.mp4")
        rel_path = f"work/brolls/{safe_scene}.mp4"
        cmd = [
            ffmpeg, "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{width}x{height}", "-pix_fmt", "rgb24", "-r", str(fps), "-i", "-",
            "-c:v", "libx264", "-preset", "fast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-color_range", "tv", "-g", "60", out_path,
        ]
        pix_mode = "RGB"

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    frame_count = 0
    try:
        for img in composer.compose_scene_stream(base_tpl, dur):
            if img.size != (width, height):
                img = img.resize((width, height), Image.Resampling.LANCZOS)
            if img.mode != pix_mode:
                img = img.convert(pix_mode)
            proc.stdin.write(img.tobytes())
            frame_count += 1
        proc.stdin.close()
        proc.stdin = None
    except Exception:
        proc.kill()
        proc.wait()
        raise

    _, stderr = proc.communicate(timeout=180)
    if proc.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError(f"ffmpeg Stickman-Studio encode failed: {(stderr or b'').decode('utf-8', 'replace')[-400:]}")

    return {
        "status": "ok",
        "engine": "stickman_studio",
        "scene_id": safe_scene,
        "template_key": tkey or "CUSTOM",
        "style_pack": style_id,
        "duration_sec": dur,
        "frames": frame_count,
        "asset": rel_path,
        "size_bytes": os.path.getsize(out_path),
    }
