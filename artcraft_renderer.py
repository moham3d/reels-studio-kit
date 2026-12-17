"""Unified ArtCraft headless pipeline (VectorCraft -> AniCraft -> EffectCraft).

Supports 1-, 2-, or 3-stage execution:
  - Stage 1 (VectorCraft): vector artwork / outlined text -> transparent SVG/PNG
  - Stage 2 (AniCraft): 2D timeline/tween/bone animation -> Lottie/WebP/APNG/sprite-sheet
  - Stage 3 (EffectCraft): compositing/VFX/expressions -> ProRes 4444 (.mov) or VP9 WebM (.webm) RGBA
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from typing import Any, Callable, Dict, List, Optional

import overlay_renderer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VECTOR_LIB_DIR = os.path.join(BASE_DIR, "libraries", "vectors")
LUCIDE_ICONS_DIR = os.path.join(BASE_DIR, "viedit", "node_modules", "lucide-static", "icons")

DEFAULT_VECTORCRAFT_CLI = "/home/mohamed/.local/bin/vectorcraft-cli"
DEFAULT_ANICRAFT_CLI = "/home/mohamed/.local/bin/anicraft-cli"
DEFAULT_QA_SCRIPT = "/home/mohamed/.gemini/config/skills/craft-animated-elements/scripts/qa_contact_sheet.sh"

SUPPORTED_OUTPUT_FORMATS = (
    "prores",
    "webm",
    "lottie",
    "webp",
    "apng",
    "svg",
    "png",
    "sprite-sheet",
)

VIDEO_OUTPUT_FORMATS = ("prores", "webm")
ANICRAFT_EXPORT_FORMATS = ("lottie", "webp", "apng", "sprite-sheet")
VECTORCRAFT_EXPORT_FORMATS = ("svg", "png")


class ArtCraftError(RuntimeError):
    """Raised when an ArtCraft CLI stage fails."""


def _resolve_cli(env_name: str, default_path: str, bin_name: str) -> str:
    configured = overlay_renderer._read_env_var(env_name)
    candidates = [configured] if configured else []
    candidates.extend([
        default_path,
        os.path.expanduser(f"~/.local/bin/{bin_name}"),
        shutil.which(bin_name) or "",
    ])
    for cand in candidates:
        if cand and os.path.isabs(cand) and os.path.isfile(cand):
            return cand
    raise ArtCraftError(
        f"{bin_name} binary not found. Set {env_name} to the absolute path of {bin_name}."
    )


def get_vectorcraft_cli() -> str:
    """Return the resolved absolute path to vectorcraft-cli."""
    return _resolve_cli("VECTORCRAFT_CLI", DEFAULT_VECTORCRAFT_CLI, "vectorcraft-cli")


def get_anicraft_cli() -> str:
    """Return the resolved absolute path to anicraft-cli."""
    return _resolve_cli("ANICRAFT_CLI", DEFAULT_ANICRAFT_CLI, "anicraft-cli")


def get_effectcraft_cli() -> str:
    """Return the resolved absolute path to effectcraft-cli."""
    return overlay_renderer.get_effectcraft_cli()


def verify_artcraft_clis() -> Dict[str, Any]:
    """Check availability and versions of all three ArtCraft CLIs."""
    out: Dict[str, Any] = {}
    for name, getter, args in (
        ("vectorcraft", get_vectorcraft_cli, ["--version"]),
        ("anicraft", get_anicraft_cli, ["--version"]),
        ("effectcraft", get_effectcraft_cli, ["info"]),
    ):
        try:
            cli = getter()
            proc = subprocess.run(
                [cli, *args],
                capture_output=True,
                text=True,
                timeout=15,
                stdin=subprocess.DEVNULL,
            )
            line = ((proc.stdout or proc.stderr) or "").strip().splitlines()[0] if (proc.stdout or proc.stderr) else ""
            out[name] = {"ok": proc.returncode == 0, "cli": cli, "summary": line}
        except Exception as exc:
            out[name] = {"ok": False, "error": str(exc)}
    return out


def query_cli_commands(tool: str, filter_str: str = "", limit: int = 60) -> Dict[str, Any]:
    """Query live command schemas from vectorcraft-cli, anicraft-cli, or effectcraft-cli."""
    t = str(tool or "").strip().lower()
    if t == "vectorcraft":
        cli = get_vectorcraft_cli()
        cmd = [cli, "commands"]
    elif t == "anicraft":
        cli = get_anicraft_cli()
        cmd = [cli, "commands"]
    elif t == "effectcraft":
        cli = get_effectcraft_cli()
        cmd = [cli, "commands", "--json"]
        if filter_str:
            cmd.extend(["--filter", filter_str])
    else:
        raise ValueError("tool must be one of: vectorcraft, anicraft, effectcraft")

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise ArtCraftError(f"{t}-cli commands failed: {(proc.stderr or proc.stdout).strip()}")

    try:
        items = json.loads(proc.stdout or "[]")
    except Exception as exc:
        raise ArtCraftError(f"Failed to parse {t}-cli commands JSON: {exc}") from exc

    if isinstance(items, list) and filter_str and t != "effectcraft":
        needle = filter_str.strip().lower()
        items = [
            it for it in items
            if isinstance(it, dict) and needle in (
                str(it.get("id") or "") + " " + str(it.get("label") or "")
            ).lower()
        ]
    total = len(items) if isinstance(items, list) else 0
    if isinstance(items, list) and limit > 0:
        items = items[:limit]
    return {"tool": t, "total": total, "returned": len(items) if isinstance(items, list) else 0, "commands": items}


def guide_payload(tool: Optional[str] = None, filter_str: str = "") -> Dict[str, Any]:
    """Return a compact ArtCraft production guide + optional live CLI command discovery."""
    payload: Dict[str, Any] = {
        "pipeline_routes": {
            "route_a_sticker_lottie": "vectorcraft_steps/parts -> anicraft_steps -> output_format='lottie'|'webp'|'apng'|'sprite-sheet'",
            "route_b_reels_overlay": "vectorcraft_steps/parts -> anicraft_steps -> effectcraft_steps/jsx -> output_format='prores' (.mov RGBA for viedit brolls[] mode='overlay') or 'webm' (VP9 RGBA)",
            "route_c_procedural_effectcraft": "effectcraft_steps or jsx -> output_format='prores'|'webm' (also available via render_overlay)",
        },
        "critical_syntax_gotchas": {
            "vectorcraft": [
                "JSON step key is 'command' (server also normalizes 'cmd') — e.g. {'command': 'shape.rectangle', 'params': {'x': 100, 'y': 100, 'width': 200, 'height': 200, 'radius': 24}} (use 'shape.rectangle', NOT 'shape.rect').",
                "Draw shapes before styling (shape.rectangle selects the new shape, then paint.setFill styles it).",
                "Colors in paint.setFill / paint.setStroke MUST be '#rrggbb' + separate 'opacity' (0-100); '#rrggbbaa' is refused. Note: paint.setFill 'opacity' is required for shapes and not accepted on text nodes.",
                "text.create x/y is the start-edge anchor (right-edge for RTL Arabic; leave right margin so punctuation like '؟' does not clip). Always run 'type.createOutlines' on text before exporting SVG for AniCraft.",
                "Use 'parts': [{name, steps}] to export multiple independent SVGs — each imports into AniCraft as its own named layer for independent choreography (select_all tweens everything together).",
                "Canvas sizing: requested width/height are automatically applied via file.new (standalone default 512x512; reel-scoped default 1080x1920). For exact 1:1 placement on a 1080x1920 reel, pass width=1080, height=1920 (viedit draws mode='overlay' across (0, 0, w, h), which stretches a 512x512 overlay to 1080x1920).",
            ],
            "anicraft": [
                "Native CLI JSON step key is 'cmd' (e.g. {'cmd': 'file.import', 'params': {'path': '...'}}); the server normalizes both 'cmd' and 'command'.",
                "Frame indexing: timeline.goto and timeline.insert_keyframe are 0-based (0..59 for 2s@30fps), whereas motion.set_key's 'frame' param behaves 1-based (1..60) and CLI flags (--frame, --from, --to) are 1-based.",
                "Motion tween span: timeline.create_motion_tween only grows a 1-frame span to 1 second by default. For longer animations, insert a keyframe at the target end frame first (timeline.insert_keyframe), then create_motion_tween, and animate properties with motion.set_key (element.set_transform tweens only export 2 keyframes without interpolation).",
                "Stage 1 SVGs are auto-imported via file.import before your anicraft_steps run (unless auto_import_svg=false, in which case anicraft_steps must import or draw its own layers).",
                "Avoid Linear easing on entrances/exits; prefer BackOut, CubicOut, SineInOut, BounceOut.",
            ],
            "effectcraft": [
                "JSON step key is 'command' (server also normalizes 'cmd') — or use 'jsx' for After Effects-style ExtendScript.",
                "JSX route: app.project.activeItem is null in --empty mode, so JSX must create its own comp first — e.g. `var comp = app.project.items.addComp('Overlay', 1080, 1920, 1, 3.0, 30);`. Property paths use slashes (e.g. prop.addKey with path: 'transform/scale').",
                "Stage 2 Lottie output is auto-imported via file.importLottie (which creates a comp named after the .json stem) unless effectcraft_steps already imports it.",
                "For reel overlays, default output_format is 'prores' (.mov ProRes 4444, actual pix_fmt yuva444p12le) or 'webm' (VP9 yuva420p) so viedit decodes full RGBA alpha.",
            ],
        },
        "supported_output_formats": list(SUPPORTED_OUTPUT_FORMATS),
        "coordinate_mapping": {
            "artboard_pixels": "VectorCraft coordinates are pixels in the file.new artboard (top-left origin): standalone default 512x512, reel-scoped default 1080x1920.",
            "reel_compositing": "viedit composites mode='overlay' via ctx.drawImage(overlay, 0, 0, w, h), stretching the overlay asset to fill the 1080x1920 reel frame. A 512x512 asset will be stretched to 1080x1920 (distorting 1:1 aspect) unless authored at width=1080, height=1920.",
            "recommendation": "Author reel overlays at width=1080, height=1920 for exact pixel placement and aspect preservation.",
            "text_anchor": "text.create x/y is the start-edge anchor (right-edge for RTL Arabic; leave right margin so punctuation does not clip).",
            "parts_layers": "parts: [{name, steps}] exports separate SVGs that import into AniCraft as named layers for independent choreography.",
            "paint_opacity": "paint.setFill / paint.setStroke opacity is 0..100 (required on shapes, not accepted on text nodes); colors must be #rrggbb.",
        },
        "vector_library": {
            "custom_dir": VECTOR_LIB_DIR,
            "lucide_dir": LUCIDE_ICONS_DIR,
            "endpoints": "GET /reels/api/vectors?q=... (MCP: list_vectors), POST /reels/api/vectors, POST /reels/api/vectors/upload",
            "usage": "Pass vector_assets: ['lucide:compass', 'my_icon.svg'] (or {name, color?}) into craft_animated_element / render_overlay(engine='artcraft') to import existing SVGs directly into AniCraft/EffectCraft without redrawing from scratch.",
        },
        "discovery": "Call get_artcraft_guide (or GET /reels/api/artcraft/guide) with tool='vectorcraft'|'anicraft'|'effectcraft' and optional filter='...' to inspect live CLI command schemas. Call list_effectcraft_effects (or GET /reels/api/effectcraft/effects) to browse all 308 built-in effects, categories, and exact parameter names.",
        "effectcraft_jsx_snippets": {
            "add_comp_boilerplate": (
                'var W = 1080, H = 1920, DUR = 3.0, FPS = 30;\n'
                'var comp = app.project.items.addComp("Overlay", W, H, 1.0, DUR, FPS);\n'
                'comp.openInViewer();\n'
                '// Keep (0,0) transparent for mandatory RGBA alpha verification\n'
                '"ok";'
            ),
            "glow_layer_style": (
                '// 1) Glow effect in JSX:\n'
                'var fx = layer.property("Effects").addProperty("Glow");\n'
                'fx.property("Glow Threshold").setValue(25);\n'
                'fx.property("Glow Radius").setValue(32);\n'
                'fx.property("Glow Intensity").setValue(1.6);\n'
                '// 2) Native Layer Styles (Outer Glow / Bevel & Emboss / Satin) via CLI commands:\n'
                '// [{"command":"layer.style.add","params":{"style":"outerGlow","layers":["MyLayer"]}},\n'
                '//  {"command":"prop.set","params":{"layer":"MyLayer","path":"layerStyles/outerGlow/color","value":[1.0,0.82,0.35,1.0]}},\n'
                '//  {"command":"prop.set","params":{"layer":"MyLayer","path":"layerStyles/outerGlow/size","value":22.0}}]'
            ),
            "particle_emitter": (
                'var solid = comp.layers.addSolid([0, 0, 0], "Burst", W, H, 1.0, DUR + 1.0);\n'
                'solid.startTime = -0.25;\n'
                'var pe = solid.property("Effects").addProperty("Particle Emitter 2D");\n'
                'pe.property("Birth Rate").setValue(14.0);\n'
                'pe.property("Longevity (sec)").setValue(1.6);\n'
                'pe.property("Producer").property("Position").setValue([W * 0.5, H * 0.48]);\n'
                'pe.property("Physics").property("Animation").setValue(1); // 1=Explosive, 5=Twirly, 6=Vortex, 7=Fire\n'
                'pe.property("Physics").property("Velocity").setValue(2.0);\n'
                'pe.property("Physics").property("Gravity").setValue(0.25);\n'
                'pe.property("Particle").property("Birth Color").setValue([0.99, 0.88, 0.28, 1.0]);\n'
                'pe.property("Particle").property("Death Color").setValue([0.98, 0.45, 0.09, 1.0]);\n'
                'pe.property("Random Seed").setValue(42);\n'
                'solid.property("Effects").addProperty("Unmult");'
            ),
            "trim_path_write_on": (
                'var sh = comp.layers.addShape();\n'
                'var g = sh.property("Contents").addProperty("ADBE Vector Group");\n'
                'var pg = g.property("Contents").addProperty("ADBE Vector Shape - Group");\n'
                'var s = new Shape(); s.vertices = [[200, 960], [540, 760], [880, 960]]; s.closed = false;\n'
                'pg.property("Path").setValue(s);\n'
                'var st = g.property("Contents").addProperty("ADBE Vector Graphic - Stroke");\n'
                'st.property("Color").setValue([0.22, 0.74, 0.97, 1.0]); st.property("Stroke Width").setValue(8);\n'
                'var trim = g.property("Contents").addProperty("ADBE Vector Filter - Trim");\n'
                'trim.property("Start").setValue(0);\n'
                'trim.property("End").setValueAtTime(0, 0); trim.property("End").setValueAtTime(1.2, 100);\n'
                'sh.property("Position").setValue([-W * 0.5, -H * 0.5]);'
            ),
            "expression_wiggle": (
                '// Organic wiggle or seamless loopOut expression on any property:\n'
                'layer.property("Position").expression = "wiggle(2.5, 18)";\n'
                'layer.property("Opacity").expression = "80 + 20 * Math.sin(time * Math.PI * 2)";\n'
                '// Looping keyframed motion:\n'
                'layer.property("Rotation").setValueAtTime(0, 0);\n'
                'layer.property("Rotation").setValueAtTime(1.0, 360);\n'
                'layer.property("Rotation").expression = "loopOut(\\"cycle\\")";'
            ),
            "camera_3d_orbit": (
                'var rig = comp.layers.addNull(); rig.threeDLayer = true; rig.property("Position").setValue([W*0.5, H*0.5, 0]);\n'
                'rig.property("Y Rotation").setValueAtTime(0, -30); rig.property("Y Rotation").setValueAtTime(DUR, 30);\n'
                'var cam = comp.layers.addCamera("HeroCam", [W*0.5, H*0.5]);\n'
                'cam.property("Position").setValue([W*0.5, H*0.5, -1600]); cam.parent = rig;\n'
                'var lt = comp.layers.addLight("KeyLight", [W*0.3, H*0.3]); lt.property("Position").setValue([W*0.3, H*0.3, -900]);\n'
                'layer.threeDLayer = true;'
            ),
        },
    }
    if tool:
        payload["live_commands"] = query_cli_commands(tool, filter_str=filter_str)
    return payload


def _run_cli(cmd: List[str], label: str, timeout: int = 180) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ArtCraftError(f"{label} failed (rc={proc.returncode}): {err[:1200]}")
    return proc


def _normalize_vc_steps(steps: List[Dict[str, Any]], width: Optional[int] = None, height: Optional[int] = None) -> List[Dict[str, Any]]:
    norm: List[Dict[str, Any]] = []
    has_file_new = False
    for st in steps:
        if not isinstance(st, dict):
            continue
        item = dict(st)
        if "command" not in item and "cmd" in item:
            item["command"] = item.pop("cmd")
        if str(item.get("command") or "") == "file.new":
            has_file_new = True
        norm.append(item)
    if not has_file_new and width and height:
        norm.insert(0, {
            "command": "file.new",
            "params": {
                "width": int(width),
                "height": int(height),
                "units": "Pixels",
                "backgroundContents": "transparent",
            },
        })
    return norm


def _normalize_ani_steps(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    norm: List[Dict[str, Any]] = []
    for st in steps:
        if not isinstance(st, dict):
            continue
        item = dict(st)
        if "cmd" not in item and "command" in item:
            item["cmd"] = item.pop("command")
        norm.append(item)
    return norm


def _qa_sheet_from_anicraft(ani_path: str, out_png: str) -> str:
    """Pure-Python fallback for .anicraft QA contact sheet (never sends .anicraft to ffmpeg)."""
    from PIL import Image, ImageDraw

    ani_cli = get_anicraft_cli()
    info = subprocess.run(
        [ani_cli, "info", ani_path],
        capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
    )
    total_frames = 1
    if info.returncode == 0:
        m = re.search(r'"totalFrames"\s*:\s*(\d+)', info.stdout or "")
        if m:
            total_frames = max(1, int(m.group(1)))

    if total_frames <= 1:
        frame_nums = [1, 1, 1, 1, 1]
    else:
        frame_nums = [
            max(1, min(total_frames, 1 + int(round((total_frames - 1) * i / 4.0))))
            for i in range(5)
        ]

    with tempfile.TemporaryDirectory(prefix="artcraft_qa_") as tmp:
        tiles: List[Image.Image] = []
        for idx, fnum in enumerate(frame_nums):
            fp = os.path.join(tmp, f"f_{idx}.png")
            r = subprocess.run(
                [ani_cli, "render", "--frame", str(fnum), "--out", fp, "--overwrite", "yes", ani_path],
                capture_output=True, text=True, timeout=45, stdin=subprocess.DEVNULL,
            )
            if r.returncode != 0 or not os.path.isfile(fp):
                raise ArtCraftError(
                    f"QA contact sheet render failed on frame {fnum}: {(r.stderr or r.stdout).strip()}"
                )
            with Image.open(fp) as im:
                rgba = im.convert("RGBA")
                tw = 270
                th = max(1, int(round(rgba.height * (tw / max(1, rgba.width)))))
                tiles.append(rgba.resize((tw, th), Image.Resampling.LANCZOS))

        tw, th = tiles[0].size
        pad = 6
        sheet_w = tw * len(tiles) + pad * (len(tiles) + 1)
        sheet_h = th + pad * 2
        sheet = Image.new("RGBA", (sheet_w, sheet_h), (34, 34, 34, 255))
        draw = ImageDraw.Draw(sheet)

        for idx, tile in enumerate(tiles):
            x0 = pad + idx * (tw + pad)
            y0 = pad
            # 16px checkerboard behind transparent RGBA tile
            sq = 16
            for cy in range(0, th, sq):
                for cx in range(0, tw, sq):
                    col = (204, 204, 204, 255) if ((cx // sq + cy // sq) % 2 == 0) else (153, 153, 153, 255)
                    draw.rectangle(
                        [x0 + cx, y0 + cy, min(x0 + tw, x0 + cx + sq) - 1, min(y0 + th, y0 + cy + sq) - 1],
                        fill=col,
                    )
            sheet.alpha_composite(tile, (x0, y0))

        sheet.convert("RGB").save(out_png, "PNG")
    return out_png


def generate_qa_contact_sheet(asset_path: str, out_png: str) -> str:
    """Generate a 5-frame checkerboard QA contact sheet PNG for ``asset_path``."""
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    if os.path.isfile(DEFAULT_QA_SCRIPT):
        # Ensure ArtCraft CLI bin directories (e.g. ~/.local/bin) are in PATH under systemd
        env = os.environ.copy()
        extra_dirs: List[str] = []
        for finder in (get_anicraft_cli, get_effectcraft_cli, get_vectorcraft_cli):
            try:
                p = finder()
                if p and os.path.isabs(p):
                    d = os.path.dirname(p)
                    if d and d not in extra_dirs:
                        extra_dirs.append(d)
            except Exception:
                pass
        if extra_dirs:
            cur_path = env.get("PATH") or ""
            env["PATH"] = os.pathsep.join(extra_dirs + ([cur_path] if cur_path else []))
        proc = subprocess.run(
            ["bash", DEFAULT_QA_SCRIPT, asset_path, out_png],
            capture_output=True,
            text=True,
            timeout=90,
            stdin=subprocess.DEVNULL,
            env=env,
        )
        if proc.returncode == 0 and os.path.isfile(out_png) and os.path.getsize(out_png) > 0:
            return out_png

    # Never pass .anicraft JSON documents to ffmpeg (ffmpeg misparses them as tedcaptions).
    if str(asset_path).lower().endswith(".anicraft"):
        return _qa_sheet_from_anicraft(asset_path, out_png)

    # Fallback for video/image assets: single-command FFmpeg 5-frame tile sheet
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    ffprobe = shutil.which("ffprobe") or "ffprobe"
    dur = 2.0
    pr = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", asset_path],
        capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
    )
    try:
        d = float((pr.stdout or "").strip())
        if d > 0:
            dur = d
    except Exception:
        pass

    cmd = [
        ffmpeg, "-y", "-v", "error", "-i", asset_path,
        "-vf", f"fps=5/{max(0.2, dur):.4f},scale=270:-1:flags=lanczos,tile=5x1:padding=6:color=0x222222ff",
        "-frames:v", "1", out_png,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if proc.returncode != 0 or not os.path.isfile(out_png):
        raise ArtCraftError(f"QA contact sheet generation failed: {(proc.stderr or proc.stdout).strip()}")
    return out_png


def _output_ext(output_format: str) -> str:
    fmt = output_format.strip().lower()
    mapping = {
        "prores": ".mov",
        "webm": ".webm",
        "lottie": ".json",
        "webp": ".webp",
        "apng": ".apng",
        "svg": ".svg",
        "png": ".png",
        "sprite-sheet": ".png",
    }
    if fmt not in mapping:
        raise ValueError(f"Unsupported output_format '{output_format}'. Expected one of: {', '.join(SUPPORTED_OUTPUT_FORMATS)}")
    return mapping[fmt]


def list_vectors(q: str = "", source: str = "all", limit: int = 100) -> Dict[str, Any]:
    """List custom SVGs in libraries/vectors/ and built-in Lucide SVGs."""
    os.makedirs(VECTOR_LIB_DIR, exist_ok=True)
    needle = str(q or "").strip().lower()
    src = str(source or "all").strip().lower()
    items: List[Dict[str, Any]] = []

    if src in ("all", "custom"):
        for fname in sorted(os.listdir(VECTOR_LIB_DIR)):
            if not fname.lower().endswith(".svg"):
                continue
            if needle and needle not in fname.lower():
                continue
            fpath = os.path.join(VECTOR_LIB_DIR, fname)
            items.append({
                "name": fname,
                "source": "custom",
                "path": fpath,
                "url": f"/reels/vectors/{fname}",
                "size_bytes": os.path.getsize(fpath),
            })

    if src in ("all", "lucide") and os.path.isdir(LUCIDE_ICONS_DIR):
        for fname in sorted(os.listdir(LUCIDE_ICONS_DIR)):
            if not fname.lower().endswith(".svg"):
                continue
            stem = fname[:-4]
            ref = f"lucide:{stem}"
            if needle and needle not in stem.lower() and needle not in ref:
                continue
            fpath = os.path.join(LUCIDE_ICONS_DIR, fname)
            items.append({
                "name": ref,
                "source": "lucide",
                "path": fpath,
                "url": f"/reels/vectors/lucide/{fname}",
                "size_bytes": os.path.getsize(fpath),
            })

    total = len(items)
    if limit > 0:
        items = items[:limit]
    return {
        "custom_dir": VECTOR_LIB_DIR,
        "lucide_dir": LUCIDE_ICONS_DIR,
        "total": total,
        "returned": len(items),
        "vectors": items,
    }


def resolve_vector_asset(spec: Any, tmp_dir: str, idx: int = 0) -> str:
    """Resolve a vector_assets entry (name, 'lucide:<icon>', or {name, color?}) to a local .svg path."""
    color = None
    if isinstance(spec, dict):
        raw_name = str(spec.get("name") or spec.get("path") or "").strip()
        color = str(spec.get("color") or "").strip() or None
    else:
        raw_name = str(spec or "").strip()
    if not raw_name:
        raise ValueError(f"vector_assets[{idx}] is empty.")

    src_path: Optional[str] = None
    if raw_name.startswith("lucide:"):
        icon_name = re.sub(r"[^a-zA-Z0-9_-]+", "", raw_name.split(":", 1)[1].removesuffix(".svg"))
        cand = os.path.join(LUCIDE_ICONS_DIR, f"{icon_name}.svg")
        if os.path.isfile(cand):
            src_path = cand
    else:
        safe_name = os.path.basename(raw_name)
        if not safe_name.lower().endswith(".svg"):
            safe_name += ".svg"
        cand = os.path.join(VECTOR_LIB_DIR, safe_name)
        if os.path.isfile(cand):
            src_path = cand
        elif os.path.isabs(raw_name) and os.path.isfile(raw_name) and raw_name.lower().endswith(".svg"):
            # Allow explicit path inside repo/libraries/data
            real = os.path.realpath(raw_name)
            if real.startswith(os.path.realpath(BASE_DIR) + os.sep):
                src_path = real

    if not src_path:
        raise ValueError(
            f"Vector asset '{raw_name}' not found. Check GET /reels/api/vectors (MCP: list_vectors) for custom SVGs or 'lucide:<name>'."
        )

    if not color:
        return src_path

    # Apply simple stroke/currentColor tint into a temporary SVG
    svg_txt = open(src_path, "r", encoding="utf-8").read()
    svg_txt = svg_txt.replace("currentColor", color)
    out_svg = os.path.join(tmp_dir, f"lib_vec_{idx}.svg")
    with open(out_svg, "w", encoding="utf-8") as f:
        f.write(svg_txt)
    return out_svg


def save_vector_svg(name: str, svg_content: str) -> Dict[str, Any]:
    """Save a custom SVG into libraries/vectors/<name>.svg."""
    os.makedirs(VECTOR_LIB_DIR, exist_ok=True)
    stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", os.path.basename(str(name or "").strip())).strip("-")
    if not stem:
        raise ValueError("Vector name is required.")
    if not stem.lower().endswith(".svg"):
        stem += ".svg"
    if "<svg" not in str(svg_content or "").lower():
        raise ValueError("Content does not appear to be valid SVG (<svg> tag missing).")
    dest = os.path.join(VECTOR_LIB_DIR, stem)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(svg_content)
    return {"name": stem, "source": "custom", "path": dest, "url": f"/reels/vectors/{stem}", "size_bytes": os.path.getsize(dest)}


def render_artcraft_pipeline(
    *,
    output_path: str,
    output_format: str = "prores",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    duration_sec: float = 3.0,
    vectorcraft_steps: Optional[List[Dict[str, Any]]] = None,
    parts: Optional[List[Dict[str, Any]]] = None,
    vector_assets: Optional[List[Any]] = None,
    anicraft_steps: Optional[List[Dict[str, Any]]] = None,
    effectcraft_steps: Optional[List[Dict[str, Any]]] = None,
    jsx: Optional[str] = None,
    comp: str = "Overlay",
    auto_import_svg: bool = True,
    qa_sheet_path: Optional[str] = None,
    on_progress: Optional[Callable[[int, str, str], None]] = None,
) -> Dict[str, Any]:
    """Execute 1, 2, or 3 ArtCraft stages and write the final asset to ``output_path``."""
    fmt = str(output_format or "prores").strip().lower()
    if fmt not in SUPPORTED_OUTPUT_FORMATS:
        raise ValueError(f"Unsupported output_format '{fmt}'. Expected: {', '.join(SUPPORTED_OUTPUT_FORMATS)}")

    has_vc = bool(vectorcraft_steps) or bool(parts)
    has_lib = bool(vector_assets)
    has_ani = bool(anicraft_steps) or fmt in ANICRAFT_EXPORT_FORMATS
    has_ec = bool(effectcraft_steps) or bool(jsx and str(jsx).strip()) or fmt in VIDEO_OUTPUT_FORMATS

    if not (has_vc or has_lib or has_ani or has_ec):
        raise ValueError("Provide at least one stage: vectorcraft_steps/parts, vector_assets, anicraft_steps, or effectcraft_steps/jsx.")

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    stages_run: List[str] = []

    with tempfile.TemporaryDirectory(prefix="artcraft_") as tmp:
        svg_paths: List[str] = []
        if has_lib and vector_assets:
            for idx, vspec in enumerate(vector_assets):
                svg_paths.append(resolve_vector_asset(vspec, tmp, idx=idx))
            stages_run.append("vector_library")
        lottie_path: Optional[str] = None

        # ---------------- Stage 1: VectorCraft ----------------
        if has_vc:
            if on_progress:
                on_progress(15, "vectorcraft", "Running VectorCraft vector generation…")
            vc_cli = get_vectorcraft_cli()
            if parts:
                for idx, part in enumerate(parts):
                    if not isinstance(part, dict):
                        continue
                    pname = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(part.get("name") or f"part_{idx}")).strip("_") or f"part_{idx}"
                    psteps = _normalize_vc_steps(part.get("steps") or [], width=int(width), height=int(height))
                    if not psteps:
                        continue
                    steps_file = os.path.join(tmp, f"vc_{pname}.json")
                    with open(steps_file, "w", encoding="utf-8") as f:
                        json.dump(psteps, f, ensure_ascii=False)
                    svg_out = os.path.join(tmp, f"{pname}.svg")
                    cmd = [vc_cli, "run", "--commands", steps_file, "--export", svg_out, "--background", "transparent"]
                    _run_cli(cmd, f"vectorcraft-cli ({pname})")
                    svg_paths.append(svg_out)
            if vectorcraft_steps:
                steps_file = os.path.join(tmp, "vc_steps.json")
                with open(steps_file, "w", encoding="utf-8") as f:
                    json.dump(_normalize_vc_steps(vectorcraft_steps, width=int(width), height=int(height)), f, ensure_ascii=False)
                out_ext = ".png" if fmt == "png" and not has_ani and not has_ec else ".svg"
                vc_out = os.path.join(tmp, f"vector_art{out_ext}")
                cmd = [vc_cli, "run", "--commands", steps_file, "--export", vc_out, "--background", "transparent"]
                if out_ext == ".png":
                    cmd.extend(["--width", str(int(width)), "--height", str(int(height))])
                _run_cli(cmd, "vectorcraft-cli")
                if out_ext == ".svg":
                    svg_paths.append(vc_out)
                elif fmt == "png" and not has_ani and not has_ec:
                    shutil.copy2(vc_out, output_path)
            stages_run.append("vectorcraft")

            if fmt in VECTORCRAFT_EXPORT_FORMATS and not has_ani and not (bool(effectcraft_steps) or bool(jsx and str(jsx).strip())):
                if fmt == "svg" and svg_paths:
                    shutil.copy2(svg_paths[0], output_path)
                alpha_info = overlay_renderer.verify_overlay_alpha(output_path) if fmt == "png" else None
                return {
                    "renderer": "artcraft",
                    "stages": stages_run,
                    "output_format": fmt,
                    "output_path": output_path,
                    "alpha_verified": bool(alpha_info),
                    "alpha_stats": alpha_info,
                    "size_bytes": os.path.getsize(output_path),
                }

        # ---------------- Stage 2: AniCraft ----------------
        run_ani = bool(anicraft_steps) or ((has_vc or has_lib) and fmt in ANICRAFT_EXPORT_FORMATS) or ((has_vc or has_lib) and has_ec and bool(anicraft_steps))
        if run_ani or (fmt in ANICRAFT_EXPORT_FORMATS):
            if on_progress:
                on_progress(40, "anicraft", "Running AniCraft 2D animation…")
            ani_cli = get_anicraft_cli()
            ani_doc = os.path.join(tmp, "anim.anicraft")
            _run_cli([
                ani_cli, "new", "--out", ani_doc,
                "--width", str(int(width)), "--height", str(int(height)), "--fps", str(int(fps)),
            ], "anicraft-cli new")

            steps_to_run: List[Dict[str, Any]] = []
            norm_ani_steps = _normalize_ani_steps(anicraft_steps or [])
            if auto_import_svg and svg_paths:
                for sp in svg_paths:
                    steps_to_run.append({"cmd": "file.import", "params": {"path": sp}})
            elif not auto_import_svg and svg_paths:
                has_explicit_import_or_draw = any(
                    str(st.get("cmd") or "").startswith(("file.import", "shape.", "draw.", "text.", "tool."))
                    for st in norm_ani_steps
                )
                if not has_explicit_import_or_draw:
                    raise ValueError(
                        "auto_import_svg=false was set with Stage 1 SVGs, but anicraft_steps has no file.import or draw step. "
                        "Set auto_import_svg=true or include an explicit file.import command."
                    )
            if norm_ani_steps:
                steps_to_run.extend(norm_ani_steps)

            if steps_to_run:
                ani_steps_file = os.path.join(tmp, "ani_steps.json")
                with open(ani_steps_file, "w", encoding="utf-8") as f:
                    json.dump(steps_to_run, f, ensure_ascii=False)
                _run_cli([
                    ani_cli, "run", ani_doc, ani_steps_file, "--save", ani_doc, "--in-place",
                ], "anicraft-cli run")

            stages_run.append("anicraft")

            if fmt in ANICRAFT_EXPORT_FORMATS:
                _run_cli([
                    ani_cli, "export", "--format", fmt, "--out", output_path, "--overwrite", "yes", ani_doc,
                ], f"anicraft-cli export ({fmt})")
                warnings: List[str] = []
                if fmt == "lottie" and os.path.isfile(output_path):
                    try:
                        ldata = json.loads(open(output_path, encoding="utf-8").read())
                        lframes = float(ldata.get("op", 0)) - float(ldata.get("ip", 0))
                        expected = float(fps) * float(duration_sec)
                        if duration_sec >= 0.5 and lframes <= 2:
                            warnings.append(
                                f"Exported Lottie has only {int(lframes)} frame(s) (expected ~{int(expected)} for {duration_sec}s @ {fps}fps). "
                                "If you expected a tweened animation, insert a keyframe at the end frame first, create_motion_tween, and use motion.set_key."
                            )
                    except Exception:
                        pass
                qa_out = None
                if qa_sheet_path:
                    qa_out = generate_qa_contact_sheet(ani_doc, qa_sheet_path)
                res_ani: Dict[str, Any] = {
                    "renderer": "artcraft",
                    "stages": stages_run,
                    "output_format": fmt,
                    "output_path": output_path,
                    "alpha_verified": fmt in ("lottie", "webp", "apng", "sprite-sheet"),
                    "qa_sheet_path": qa_out,
                    "size_bytes": os.path.getsize(output_path),
                }
                if fmt == "sprite-sheet" and os.path.isfile(output_path):
                    try:
                        from PIL import Image as _PILImage
                        with _PILImage.open(output_path) as _im:
                            sheet_w, sheet_h = _im.size
                        frame_w = int(width)
                        frame_h = int(height)
                        cols = max(1, sheet_w // max(1, frame_w))
                        rows = max(1, sheet_h // max(1, frame_h))
                        est_count = min(cols * rows, max(1, int(round(float(fps) * float(duration_sec)))))
                        res_ani["sprite_grid"] = {
                            "sheet_w": sheet_w,
                            "sheet_h": sheet_h,
                            "frame_w": frame_w,
                            "frame_h": frame_h,
                            "cols": cols,
                            "rows": rows,
                            "count": est_count,
                        }
                    except Exception:
                        pass
                if warnings:
                    res_ani["warnings"] = warnings
                return res_ani

            # Export Lottie for Stage 3 EffectCraft
            lottie_path = os.path.join(tmp, "anim_stage2.json")
            _run_cli([
                ani_cli, "export", "--format", "lottie", "--out", lottie_path, "--overwrite", "yes", ani_doc,
            ], "anicraft-cli export (lottie)")

        # ---------------- Stage 3: EffectCraft ----------------
        if on_progress:
            on_progress(68, "effectcraft", "Compositing & rendering RGBA video via EffectCraft…")
        ec_cli = get_effectcraft_cli()
        ecproj = os.path.join(tmp, "element.ecproj")

        if jsx and str(jsx).strip():
            # If Stage 2 produced a Lottie, pre-import it before running JSX
            if lottie_path and os.path.isfile(lottie_path):
                pre_steps = [{"command": "file.importLottie", "params": {"path": lottie_path}}]
                pre_file = os.path.join(tmp, "ec_pre.json")
                with open(pre_file, "w", encoding="utf-8") as f:
                    json.dump(pre_steps, f, ensure_ascii=False)
                _run_cli([ec_cli, "--empty", "run", "--commands", pre_file, "--save-as", ecproj], "effectcraft-cli importLottie")
                jsx_file = os.path.join(tmp, "build.jsx")
                with open(jsx_file, "w", encoding="utf-8") as f:
                    f.write(jsx)
                _run_cli([ec_cli, "--project", ecproj, "script", jsx_file, "--save"], "effectcraft-cli script")
            else:
                jsx_file = os.path.join(tmp, "build.jsx")
                with open(jsx_file, "w", encoding="utf-8") as f:
                    f.write(jsx)
                _run_cli([ec_cli, "--empty", "script", jsx_file, "--save-as", ecproj], "effectcraft-cli script")
        else:
            ec_cmds: List[Dict[str, Any]] = []
            already_imports = any(
                isinstance(c, dict) and str(c.get("command") or c.get("id") or "") in ("file.importLottie", "file.import")
                for c in (effectcraft_steps or [])
            )
            if lottie_path and os.path.isfile(lottie_path) and not already_imports:
                ec_cmds.append({"command": "file.importLottie", "params": {"path": lottie_path}})
            elif svg_paths and not already_imports and not (effectcraft_steps):
                ec_cmds.append({"command": "comp.new", "params": {"name": comp, "width": int(width), "height": int(height), "fps": int(fps), "duration": float(duration_sec)}})
                ec_cmds.append({"command": "file.import", "params": {"paths": svg_paths, "addToComp": True}})
            if effectcraft_steps:
                for st in effectcraft_steps:
                    if isinstance(st, dict):
                        item = dict(st)
                        if "command" not in item and "cmd" in item:
                            item["command"] = item.pop("cmd")
                        ec_cmds.append(item)
            if not ec_cmds:
                raise ValueError("No EffectCraft commands or JSX provided for video render.")

            ec_file = os.path.join(tmp, "ec_steps.json")
            with open(ec_file, "w", encoding="utf-8") as f:
                json.dump(ec_cmds, f, ensure_ascii=False)
            _run_cli([ec_cli, "--empty", "run", "--commands", ec_file, "--save-as", ecproj], "effectcraft-cli run")

        # Determine target composition
        target_comp = comp
        if lottie_path and os.path.isfile(lottie_path) and comp == "Overlay":
            # file.importLottie creates a comp named after the .json stem ("anim_stage2")
            target_comp = os.path.splitext(os.path.basename(lottie_path))[0]
            info_proc = subprocess.run([ec_cli, "--project", ecproj, "info", "--json"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
            if info_proc.returncode == 0:
                try:
                    info_data = json.loads(info_proc.stdout or "{}")
                    comps = info_data.get("compositions") or info_data.get("comps") or []
                    if isinstance(comps, list) and comps:
                        first_c = comps[0]
                        cname = first_c.get("name") if isinstance(first_c, dict) else str(first_c)
                        if cname:
                            target_comp = cname
                except Exception:
                    pass

        if fmt == "webm":
            tmp_mov = os.path.join(tmp, "ec_rgba.mov")
            render_cmd = [
                ec_cli, "--project", ecproj, "render",
                "--comp", target_comp,
                "--out", tmp_mov,
                "--channels", "rgba",
                "--fps", str(int(fps)),
                "--format", "prores", "--prores", "4444",
            ]
            _run_cli(render_cmd, "effectcraft-cli render (prores->webm)", timeout=300)
            ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
            _run_cli([
                ffmpeg, "-y", "-v", "error",
                "-i", tmp_mov,
                "-c:v", "libvpx-vp9",
                "-pix_fmt", "yuva420p",
                "-auto-alt-ref", "0",
                "-b:v", "0", "-crf", "24",
                "-deadline", "good", "-cpu-used", "2",
                "-an",
                output_path,
            ], "ffmpeg transcode (webm yuva420p)", timeout=300)
        else:
            render_cmd = [
                ec_cli, "--project", ecproj, "render",
                "--comp", target_comp,
                "--out", output_path,
                "--channels", "rgba",
                "--fps", str(int(fps)),
                "--format", "prores", "--prores", "4444",
            ]
            _run_cli(render_cmd, f"effectcraft-cli render ({fmt})", timeout=300)
        stages_run.append("effectcraft")

    if on_progress:
        on_progress(90, "verifying", "Verifying RGBA alpha channel…")
    alpha_stats = overlay_renderer.verify_overlay_alpha(output_path)

    qa_out = None
    if qa_sheet_path:
        qa_out = generate_qa_contact_sheet(output_path, qa_sheet_path)

    if on_progress:
        on_progress(100, "done", "ArtCraft render complete.")

    return {
        "renderer": "artcraft",
        "stages": stages_run,
        "output_format": fmt,
        "output_path": output_path,
        "comp": target_comp,
        "duration_sec": float(duration_sec),
        "pix_fmt": alpha_stats.get("pix_fmt", ""),
        "alpha_verified": True,
        "alpha_stats": alpha_stats,
        "qa_sheet_path": qa_out,
        "size_bytes": os.path.getsize(output_path),
    }


def make_job_id() -> str:
    """Return a short URL-safe job ID for standalone ArtCraft outputs."""
    return uuid.uuid4().hex[:12]
