"""Headless Blender 5.x scene renderer for Reels Studio 3D Lane.

Invoked by blender_3d_renderer.py as:
    blender --background --factory-startup --python blender_workers/render_scene.py -- --spec <spec.json>

Renders PNG frame sequence into spec["frames_dir"].
Supports:
  - Input: single `model_path` (.glb/.gltf/.blend), multi-object `objects[]`, or empty scene for `blender_script`
  - Engines: BLENDER_EEVEE (default, with legacy EEVEE_NEXT fallback) or CYCLES (CUDA/OPTIX opt-in)
  - Style: paper-collage-3d (aged newsprint/tan + ink-black + halftone gray + hot-red/mustard accents,
    flat matte documentary lighting, solidified inverted-hull ink outlines) or raw
  - Camera: named presets (`turntable`, `orbit`, `push-in`, `cutaway-reveal`) OR custom `camera_keyframes[]`
  - Object motion: `object_anim[]` (per-part or global location/rotation/scale keyframes + `explode` reveal)
  - Full power: optional `blender_script` (custom Python `bpy` executed with `bpy`, `math`, `Vector`, `scene`,
    `meshes`, `center`, `size`, `max_dim`, `total_frames`, `spec` in scope)
  - Transparent RGBA background when spec["transparent"] is True
"""

from __future__ import annotations

import json
import math
import os
import sys
import traceback

import bpy
from mathutils import Vector

PAPER_COLLAGE_PALETTE = {
    "newsprint": (0.910, 0.871, 0.784, 1.0),   # #E8DEC8
    "ink_black": (0.102, 0.094, 0.086, 1.0),   # #1A1816
    "halftone":  (0.557, 0.541, 0.510, 1.0),   # #8E8A82
    "hot_red":   (0.851, 0.220, 0.161, 1.0),   # #D93829
    "mustard":   (0.831, 0.620, 0.165, 1.0),   # #D49E2A
}


def _parse_args() -> dict:
    argv = sys.argv
    if "--" not in argv:
        raise RuntimeError("Missing '-- --spec <path>' arguments.")
    user_args = argv[argv.index("--") + 1 :]
    spec_path = None
    for i, arg in enumerate(user_args):
        if arg == "--spec" and i + 1 < len(user_args):
            spec_path = user_args[i + 1]
    if not spec_path or not os.path.isfile(spec_path):
        raise RuntimeError(f"Spec file not found: {spec_path}")
    with open(spec_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _import_model(model_path: str) -> list:
    ext = os.path.splitext(model_path)[1].lower()
    if ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=model_path)
        return [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if ext in (".glb", ".gltf"):
        before = set(bpy.context.scene.objects)
        bpy.ops.import_scene.gltf(filepath=model_path)
        return [o for o in bpy.context.scene.objects if o not in before and o.type == "MESH"]
    raise RuntimeError(f"Unsupported model extension: {ext}")


def _import_objects(objects_spec: list) -> list:
    all_meshes = []
    for idx, entry in enumerate(objects_spec):
        mpath = entry["model_path"]
        new_meshes = _import_model(mpath)
        if not new_meshes:
            continue
        parent = bpy.data.objects.new(entry.get("name") or f"Obj_{idx}", None)
        bpy.context.scene.collection.objects.link(parent)
        loc = entry.get("location")
        rot = entry.get("rotation")
        scl = entry.get("scale")
        if loc and len(loc) == 3:
            parent.location = tuple(float(v) for v in loc)
        if rot and len(rot) == 3:
            parent.rotation_euler = tuple(math.radians(float(v)) for v in rot)
        if scl is not None:
            if isinstance(scl, (int, float)):
                parent.scale = (float(scl), float(scl), float(scl))
            elif len(scl) == 3:
                parent.scale = tuple(float(v) for v in scl)
        for m in new_meshes:
            if m.parent is None:
                m.parent = parent
        all_meshes.extend(new_meshes)
    bpy.context.view_layer.update()
    return all_meshes


def _compute_bounds(meshes: list) -> tuple[Vector, Vector, float]:
    if not meshes:
        return Vector((0, 0, 0)), Vector((1, 1, 1)), 1.0
    xs, ys, zs = [], [], []
    for obj in meshes:
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            xs.append(wc.x)
            ys.append(wc.y)
            zs.append(wc.z)
    bmin = Vector((min(xs), min(ys), min(zs)))
    bmax = Vector((max(xs), max(ys), max(zs)))
    center = (bmin + bmax) * 0.5
    size = bmax - bmin
    max_dim = max(size.x, size.y, size.z, 0.001)
    return center, size, max_dim


def _ensure_ink_outline_material() -> bpy.types.Material:
    name = "__ReelsInkOutline__"
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name=name)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        emit = nt.nodes.new("ShaderNodeEmission")
        emit.inputs["Color"].default_value = PAPER_COLLAGE_PALETTE["ink_black"]
        emit.inputs["Strength"].default_value = 1.0
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        mat.use_backface_culling = True
    return mat


def _make_matte_collage_material(name: str, rgba: tuple) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Roughness"].default_value = 0.94
    bsdf.inputs["Metallic"].default_value = 0.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.08
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _apply_paper_collage_style(meshes: list, max_dim: float, accent: str = "hot_red") -> None:
    accent_rgba = PAPER_COLLAGE_PALETTE.get(accent, PAPER_COLLAGE_PALETTE["hot_red"])
    palette_cycle = [
        PAPER_COLLAGE_PALETTE["newsprint"],
        PAPER_COLLAGE_PALETTE["halftone"],
        PAPER_COLLAGE_PALETTE["mustard"],
        accent_rgba,
    ]

    for idx, obj in enumerate(meshes):
        if obj.name.startswith("__"):
            continue
        if not obj.data.materials:
            obj.data.materials.append(_make_matte_collage_material(f"__Collage_{idx}__", palette_cycle[idx % len(palette_cycle)]))
        else:
            for m_idx, mat in enumerate(list(obj.data.materials)):
                if mat is None:
                    obj.data.materials[m_idx] = _make_matte_collage_material(f"__Collage_{idx}_{m_idx}__", palette_cycle[idx % len(palette_cycle)])
                elif mat.use_nodes and mat.node_tree:
                    for node in mat.node_tree.nodes:
                        if node.type == "BSDF_PRINCIPLED":
                            node.inputs["Roughness"].default_value = max(float(node.inputs["Roughness"].default_value), 0.88)
                            node.inputs["Metallic"].default_value = min(float(node.inputs["Metallic"].default_value), 0.12)
                            if "Specular IOR Level" in node.inputs:
                                node.inputs["Specular IOR Level"].default_value = 0.08


def _enable_freestyle_ink_edges(width: int) -> None:
    scene = bpy.context.scene
    scene.render.use_freestyle = True
    scene.render.line_thickness_mode = "ABSOLUTE"
    thickness = max(2.0, round(float(width) * 0.0032, 2))
    scene.render.line_thickness = thickness
    for vl in scene.view_layers:
        vl.use_freestyle = True
        fs = vl.freestyle_settings
        fs.crease_angle = math.radians(130.0)
        if not fs.linesets:
            ls = fs.linesets.new("ReelsInkLines")
        else:
            ls = fs.linesets[0]
        ls.select_silhouette = True
        ls.select_border = True
        ls.select_crease = True
        ls.select_external_contour = True
        ls.select_edge_mark = False
        ls.visibility = "VISIBLE"
        # Keep the ground shadow plane free of horizon ink lines
        ink_col = bpy.data.collections.get("__ReelsInkSubject__")
        if ink_col is None:
            ink_col = bpy.data.collections.new("__ReelsInkSubject__")
            scene.collection.children.link(ink_col)
        for obj in scene.objects:
            if obj.type == "MESH" and not obj.name.startswith("__ReelsGround"):
                if obj.name not in ink_col.objects:
                    ink_col.objects.link(obj)
        ls.select_by_collection = True
        ls.collection = ink_col
        ls.collection_negation = "INCLUSIVE"
        if ls.linestyle is None:
            ls.linestyle = bpy.data.linestyles.new("ReelsInkStyle")
        lst = ls.linestyle
        lst.color = PAPER_COLLAGE_PALETTE["ink_black"][:3]
        lst.thickness = thickness
        lst.alpha = 0.96


def _add_ground_plane(center: Vector, size: Vector, max_dim: float, transparent: bool, style: str) -> None:
    scene = bpy.context.scene
    ground_z = center.z - size.z * 0.5 - 0.001
    plane_size = max(10.0, max_dim * 14.0)
    bpy.ops.mesh.primitive_plane_add(size=plane_size, location=(center.x, center.y, ground_z))
    plane = bpy.context.active_object
    plane.name = "__ReelsGroundShadow__"
    if transparent:
        plane.is_shadow_catcher = True
        mat = _make_matte_collage_material("__GroundShadowMat__", PAPER_COLLAGE_PALETTE["newsprint"])
    elif style == "paper-collage-3d":
        mat = _make_matte_collage_material("__GroundNewsprintMat__", PAPER_COLLAGE_PALETTE["newsprint"])
    else:
        mat = _make_matte_collage_material("__GroundNeutralMat__", (0.14, 0.14, 0.15, 1.0))
    plane.data.materials.append(mat)


def _setup_lighting_and_world(transparent: bool, style: str, center: Vector, max_dim: float) -> None:
    scene = bpy.context.scene
    world = bpy.data.worlds.get("ReelsWorld") or bpy.data.worlds.new("ReelsWorld")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes.get("Background")
    if bg:
        if style == "paper-collage-3d":
            # Procedural warm newsprint backdrop with subtle archival grain variation
            tex_coord = nt.nodes.new("ShaderNodeTexCoord")
            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.inputs["Scale"].default_value = 18.0
            noise.inputs["Detail"].default_value = 6.0
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].position = 0.25
            ramp.color_ramp.elements[0].color = (0.878, 0.831, 0.733, 1.0)
            ramp.color_ramp.elements[1].position = 0.85
            ramp.color_ramp.elements[1].color = (0.933, 0.898, 0.820, 1.0)
            nt.links.new(tex_coord.outputs["Generated"], noise.inputs["Vector"])
            nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
            nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
            bg.inputs["Strength"].default_value = 0.45
        else:
            bg.inputs["Color"].default_value = (0.12, 0.12, 0.13, 1.0)
            bg.inputs["Strength"].default_value = 0.65

    scene.render.film_transparent = bool(transparent)

    dist = max(2.5, max_dim * 2.5)
    # Strong raking key light from the side for sculptural relief and crisp ground shadow
    key_data = bpy.data.lights.new("KeyLight", type="AREA")
    key_data.energy = 380.0 * (dist / 2.5) ** 2
    key_data.size = dist * 0.22
    key_data.color = (1.0, 0.95, 0.85)
    key_obj = bpy.data.objects.new("KeyLight", key_data)
    scene.collection.objects.link(key_obj)
    key_obj.location = center + Vector((dist * 1.45, -dist * 0.28, dist * 0.52))
    key_obj.rotation_euler = (center - key_obj.location).to_track_quat("-Z", "Y").to_euler()

    # Soft opposite fill so shaded planes stay legible like ink/paper illustration
    fill_data = bpy.data.lights.new("FillLight", type="AREA")
    fill_data.energy = 32.0 * (dist / 2.5) ** 2
    fill_data.size = dist * 1.5
    fill_data.color = (0.92, 0.94, 0.98)
    fill_obj = bpy.data.objects.new("FillLight", fill_data)
    scene.collection.objects.link(fill_obj)
    fill_obj.location = center + Vector((-dist * 1.2, -dist * 0.45, dist * 0.55))
    fill_obj.rotation_euler = (center - fill_obj.location).to_track_quat("-Z", "Y").to_euler()


def _configure_engine(engine_req: str, samples: int, width: int, height: int, fps: int, total_frames: int) -> None:
    scene = bpy.context.scene
    scene.render.resolution_x = int(width)
    scene.render.resolution_y = int(height)
    scene.render.resolution_percentage = 100
    scene.render.fps = int(fps)
    scene.frame_start = 1
    scene.frame_end = max(2, int(total_frames))
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"

    req = (engine_req or "eevee").strip().lower()
    if req == "cycles":
        scene.render.engine = "CYCLES"
        scene.cycles.samples = max(8, int(samples or 32))
        scene.cycles.use_denoising = True
        prefs = bpy.context.preferences.addons.get("cycles")
        gpu_ok = False
        if prefs:
            cprefs = prefs.preferences
            for dev_type in ("OPTIX", "CUDA"):
                try:
                    cprefs.compute_device_type = dev_type
                    cprefs.get_devices()
                    devs = [d for d in cprefs.devices if d.type == dev_type]
                    if devs:
                        for d in cprefs.devices:
                            d.use = (d.type == dev_type)
                        scene.cycles.device = "GPU"
                        gpu_ok = True
                        break
                except Exception:
                    continue
        if not gpu_ok:
            scene.cycles.device = "CPU"
    else:
        available = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
        if "BLENDER_EEVEE_NEXT" in available:
            scene.render.engine = "BLENDER_EEVEE_NEXT"
        elif "BLENDER_EEVEE" in available:
            scene.render.engine = "BLENDER_EEVEE"
        else:
            scene.render.engine = available[0]
        if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = max(4, int(samples or 16))


def _keyframe_frame(item: dict, total_frames: int) -> int:
    if "frame" in item and item["frame"] is not None:
        return max(1, min(total_frames, int(item["frame"])))
    t = float(item.get("t", 0.0))
    t = max(0.0, min(1.0, t))
    return max(1, min(total_frames, int(round(1 + t * (total_frames - 1)))))


def _apply_object_animations(meshes: list, center: Vector, max_dim: float, object_anim: list, total_frames: int) -> None:
    if not object_anim:
        return
    scene = bpy.context.scene
    by_name = {o.name.lower(): o for o in meshes}

    for entry in object_anim:
        if not isinstance(entry, dict):
            continue
        action_type = str(entry.get("action") or entry.get("key") or "").strip().lower()
        target_name = str(entry.get("part") or "").strip().lower()
        if target_name:
            targets = [o for n, o in by_name.items() if target_name in n]
        else:
            targets = list(meshes)
        if not targets:
            continue

        if action_type == "explode":
            factor = float(entry.get("factor", 0.45))
            start_f = max(1, min(total_frames, int(round(1 + float(entry.get("t_start", 0.1)) * (total_frames - 1)))))
            end_f = max(start_f + 1, min(total_frames, int(round(1 + float(entry.get("t_end", 0.85)) * (total_frames - 1)))))
            for obj in targets:
                base_loc = obj.location.copy()
                wc = obj.matrix_world.translation
                delta = wc - center
                if delta.length < 0.001:
                    delta = Vector((0.0, 0.0, max_dim * 0.25))
                push = delta.normalized() * (max_dim * factor)
                scene.frame_set(start_f)
                obj.location = base_loc
                obj.keyframe_insert(data_path="location", frame=start_f)
                scene.frame_set(end_f)
                obj.location = base_loc + push
                obj.keyframe_insert(data_path="location", frame=end_f)
            continue

        if action_type == "spin":
            axis_idx = {"x": 0, "y": 1, "z": 2}.get(str(entry.get("axis", "z")).lower(), 2)
            turns = float(entry.get("turns", 1.0))
            for obj in targets:
                base_rot = obj.rotation_euler.copy()
                scene.frame_set(1)
                obj.rotation_euler = base_rot
                obj.keyframe_insert(data_path="rotation_euler", frame=1)
                end_rot = base_rot.copy()
                end_rot[axis_idx] += turns * math.pi * 2.0
                scene.frame_set(total_frames)
                obj.rotation_euler = end_rot
                obj.keyframe_insert(data_path="rotation_euler", frame=total_frames)
            continue

        # Explicit keyframe transform: location / rotation (deg) / scale
        frame = _keyframe_frame(entry, total_frames)
        val = entry.get("value")
        if val is None:
            continue
        scene.frame_set(frame)
        for obj in targets:
            if action_type == "location" and len(val) == 3:
                obj.location = tuple(float(v) for v in val)
                obj.keyframe_insert(data_path="location", frame=frame)
            elif action_type == "rotation" and len(val) == 3:
                obj.rotation_euler = tuple(math.radians(float(v)) for v in val)
                obj.keyframe_insert(data_path="rotation_euler", frame=frame)
            elif action_type == "scale":
                if isinstance(val, (int, float)):
                    obj.scale = (float(val), float(val), float(val))
                elif len(val) == 3:
                    obj.scale = tuple(float(v) for v in val)
                obj.keyframe_insert(data_path="scale", frame=frame)


def _animate_camera(
    camera_preset: str,
    center: Vector,
    size: Vector,
    max_dim: float,
    total_frames: int,
    camera_keyframes: list | None = None,
) -> bpy.types.Object:
    scene = bpy.context.scene
    cam_data = bpy.data.cameras.new("ReelsCamera")
    cam_data.lens = 50.0
    cam_obj = bpy.data.objects.new("ReelsCamera", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    aspect = scene.render.resolution_x / max(1, scene.render.resolution_y)
    # Tighter hero framing so the subject fills the vertical 9:16 or 16:9 frame boldly
    base_dist = max_dim * (1.85 if aspect < 1.0 else 1.55)
    preset = (camera_preset or "turntable").strip().lower()

    def _set_cam(frame: int, loc: Vector, target: Vector, lens: float | None = None) -> None:
        scene.frame_set(frame)
        cam_obj.location = loc
        direction = target - loc
        if direction.length > 1e-6:
            cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        cam_obj.keyframe_insert(data_path="location", frame=frame)
        cam_obj.keyframe_insert(data_path="rotation_euler", frame=frame)
        if lens is not None:
            cam_data.lens = float(lens)
            cam_data.keyframe_insert(data_path="lens", frame=frame)

    if camera_keyframes and isinstance(camera_keyframes, list):
        for kf in camera_keyframes:
            if not isinstance(kf, dict):
                continue
            frame = _keyframe_frame(kf, total_frames)
            loc_raw = kf.get("location") or [0.0, -base_dist, base_dist * 0.25]
            tgt_raw = kf.get("target") or [center.x, center.y, center.z]
            loc = Vector((float(loc_raw[0]), float(loc_raw[1]), float(loc_raw[2])))
            tgt = Vector((float(tgt_raw[0]), float(tgt_raw[1]), float(tgt_raw[2])))
            _set_cam(frame, loc, tgt, kf.get("lens"))
    elif preset == "push-in":
        _set_cam(1, center + Vector((0.35 * base_dist, -base_dist * 1.15, 0.25 * base_dist)), center)
        _set_cam(total_frames, center + Vector((0.12 * base_dist, -base_dist * 0.68, 0.14 * base_dist)), center)
    elif preset == "cutaway-reveal":
        _set_cam(1, center + Vector((base_dist * 0.9, -base_dist * 0.9, base_dist * 0.55)), center + Vector((0, 0, size.z * 0.18)))
        _set_cam(max(2, total_frames // 2), center + Vector((0.0, -base_dist * 0.82, base_dist * 0.12)), center)
        _set_cam(total_frames, center + Vector((-base_dist * 0.55, -base_dist * 0.78, -base_dist * 0.05)), center - Vector((0, 0, size.z * 0.08)))
    elif preset == "orbit":
        for step in range(5):
            frac = step / 4.0
            frame = max(1, min(total_frames, int(round(1 + frac * (total_frames - 1)))))
            ang = frac * math.pi * 1.25 - math.pi * 0.45
            elev = 0.28 + 0.18 * math.sin(frac * math.pi)
            loc = center + Vector((math.sin(ang) * base_dist, -math.cos(ang) * base_dist, elev * base_dist))
            _set_cam(frame, loc, center)
    else:
        steps = 9
        for step in range(steps):
            frac = step / float(steps - 1)
            frame = max(1, min(total_frames, int(round(1 + frac * (total_frames - 1)))))
            ang = frac * math.pi * 2.0
            loc = center + Vector((math.sin(ang) * base_dist, -math.cos(ang) * base_dist, 0.26 * base_dist))
            _set_cam(frame, loc, center)

    if cam_obj.animation_data and cam_obj.animation_data.action:
        act = cam_obj.animation_data.action
        fcurves = getattr(act, "fcurves", [])
        for fc in fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR" if (not camera_keyframes and preset == "turntable") else "BEZIER"
    return cam_obj


def main() -> None:
    spec = _parse_args()
    frames_dir = spec["frames_dir"]
    os.makedirs(frames_dir, exist_ok=True)

    style = (spec.get("style") or "paper-collage-3d").strip().lower()
    engine = (spec.get("engine") or "eevee").strip().lower()
    camera_preset = (spec.get("camera_preset") or "turntable").strip().lower()
    camera_keyframes = spec.get("camera_keyframes") or None
    object_anim = spec.get("object_anim") or []
    blender_script = spec.get("blender_script") or ""
    transparent = bool(spec.get("transparent", False))
    width = int(spec.get("width", 1080))
    height = int(spec.get("height", 1920))
    fps = int(spec.get("fps", 60))
    duration_sec = float(spec.get("duration_sec", 3.0))
    samples = int(spec.get("samples", 16 if engine != "cycles" else 32))
    accent = str(spec.get("accent", "hot_red"))
    total_frames = max(2, int(round(duration_sec * fps)))

    _clear_scene()
    objects_spec = spec.get("objects") or []
    model_path = spec.get("model_path") or ""
    if objects_spec:
        meshes = _import_objects(objects_spec)
    elif model_path:
        meshes = _import_model(model_path)
    else:
        meshes = []

    center, size, max_dim = _compute_bounds(meshes)

    if style == "paper-collage-3d" and meshes:
        _apply_paper_collage_style(meshes, max_dim, accent=accent)
        _enable_freestyle_ink_edges(width)

    if meshes:
        _add_ground_plane(center, size, max_dim, transparent=transparent, style=style)

    _setup_lighting_and_world(transparent, style, center, max_dim)
    _configure_engine(engine, samples, width, height, fps, total_frames)
    cam_obj = _animate_camera(camera_preset, center, size, max_dim, total_frames, camera_keyframes=camera_keyframes)
    _apply_object_animations(meshes, center, max_dim, object_anim, total_frames)

    if blender_script and isinstance(blender_script, str) and blender_script.strip():
        exec_ns = {
            "bpy": bpy,
            "math": math,
            "Vector": Vector,
            "scene": bpy.context.scene,
            "meshes": meshes,
            "camera": cam_obj,
            "center": center,
            "size": size,
            "max_dim": max_dim,
            "total_frames": total_frames,
            "spec": spec,
            "PAPER_COLLAGE_PALETTE": PAPER_COLLAGE_PALETTE,
        }
        exec(compile(blender_script, "<agent_blender_script>", "exec"), exec_ns)

    scene = bpy.context.scene
    scene.render.filepath = os.path.join(frames_dir, "frame_")
    bpy.ops.render.render(animation=True)
    print(f"REELS_BLENDER_DONE frames={total_frames} engine={scene.render.engine}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
