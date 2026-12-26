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

def _srgb_channel_to_linear(c: float) -> float:
    c = max(0.0, min(1.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _hex_to_linear_rgba(hex_str: str, fallback: tuple = (0.807, 0.730, 0.578, 1.0)) -> tuple:
    s = str(hex_str or "").strip()
    if len(s) == 7 and s.startswith("#"):
        try:
            r = _srgb_channel_to_linear(int(s[1:3], 16) / 255.0)
            g = _srgb_channel_to_linear(int(s[3:5], 16) / 255.0)
            b = _srgb_channel_to_linear(int(s[5:7], 16) / 255.0)
            return (r, g, b, 1.0)
        except Exception:
            return fallback
    return fallback


PAPER_COLLAGE_PALETTE = {
    "newsprint": _hex_to_linear_rgba("#E8DEC8"),
    "ink_black": _hex_to_linear_rgba("#1A1816"),
    "halftone":  _hex_to_linear_rgba("#8E8A82"),
    "hot_red":   _hex_to_linear_rgba("#D93829"),
    "mustard":   _hex_to_linear_rgba("#D49E2A"),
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


def _make_matte_collage_material(
    name: str,
    rgba: tuple,
    *,
    roughness: float = 0.92,
    texture_path: str | None = None,
    texture_scale: float = 1.0,
    bump_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Roughness"].default_value = max(0.0, min(1.0, float(roughness)))
    bsdf.inputs["Metallic"].default_value = 0.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.08
    _attach_surface_texture_and_bump(nt, bsdf, rgba, texture_path=texture_path, texture_scale=texture_scale, bump_strength=bump_strength)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _attach_surface_texture_and_bump(
    nt: bpy.types.NodeTree,
    bsdf: bpy.types.Node,
    tint_rgba: tuple,
    *,
    texture_path: str | None = None,
    texture_scale: float = 1.0,
    repeat: list | None = None,
    offset: list | None = None,
    bump_strength: float = 0.0,
) -> None:
    rx, ry = (float(repeat[0]), float(repeat[1])) if repeat and len(repeat) == 2 else (max(0.05, float(texture_scale or 1.0)),) * 2
    ox, oy = (float(offset[0]), float(offset[1])) if offset and len(offset) == 2 else (0.0, 0.0)
    if texture_path and os.path.isfile(texture_path):
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (rx, ry, 1.0)
        mapping.inputs["Location"].default_value = (ox, oy, 0.0)
        tex_img = nt.nodes.new("ShaderNodeTexImage")
        img = bpy.data.images.load(texture_path, check_existing=True)
        tex_img.image = img
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 0.65
        mix.inputs["A"].default_value = tint_rgba
        nt.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])
        nt.links.new(mapping.outputs["Vector"], tex_img.inputs["Vector"])
        nt.links.new(tex_img.outputs["Color"], mix.inputs["B"])
        nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
        if bump_strength and bump_strength > 0.001:
            bump = nt.nodes.new("ShaderNodeBump")
            bump.inputs["Strength"].default_value = min(2.0, float(bump_strength))
            bump.inputs["Distance"].default_value = 0.015
            nt.links.new(tex_img.outputs["Color"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    elif bump_strength and bump_strength > 0.001:
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 42.0 * max(0.05, rx)
        noise.inputs["Detail"].default_value = 6.0
        noise.inputs["Roughness"].default_value = 0.65
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = min(2.0, float(bump_strength))
        bump.inputs["Distance"].default_value = 0.01
        nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])


def _apply_material_overrides(meshes: list, materials_cfg: dict | None = None) -> None:
    """Apply explicit per-part / per-material overrides without touching unmatched GLB materials."""
    mc = materials_cfg or {}
    overrides = mc.get("overrides") if isinstance(mc.get("overrides"), list) else []
    if not overrides:
        return
    for ov in overrides:
        if not isinstance(ov, dict):
            continue
        target = str(ov.get("target") or "").strip().lower()
        if not target:
            continue
        for obj in meshes:
            if obj.name.startswith("__"):
                continue
            obj_match = target in obj.name.lower()
            mats = list(obj.data.materials) if obj.data.materials else []
            if not mats and obj_match:
                base = _hex_to_linear_rgba(ov.get("base_color"), (0.7, 0.7, 0.7, 1.0)) if ov.get("base_color") else (0.7, 0.7, 0.7, 1.0)
                new_mat = _make_matte_collage_material(f"__Override_{obj.name}__", base, roughness=float(ov.get("roughness") or 0.5))
                obj.data.materials.append(new_mat)
                mats = [new_mat]
            for mat in mats:
                if mat is None:
                    continue
                if not obj_match and target not in mat.name.lower():
                    continue
                mat.use_nodes = True
                nt = mat.node_tree
                if not nt:
                    continue
                bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is None:
                    continue
                if ov.get("base_color"):
                    tint = _hex_to_linear_rgba(ov["base_color"])
                    bsdf.inputs["Base Color"].default_value = tint
                else:
                    tint = tuple(bsdf.inputs["Base Color"].default_value)
                if ov.get("roughness") is not None:
                    bsdf.inputs["Roughness"].default_value = max(0.0, min(1.0, float(ov["roughness"])))
                if ov.get("metallic") is not None:
                    bsdf.inputs["Metallic"].default_value = max(0.0, min(1.0, float(ov["metallic"])))
                if ov.get("emission_color") and "Emission Color" in bsdf.inputs:
                    bsdf.inputs["Emission Color"].default_value = _hex_to_linear_rgba(ov["emission_color"])
                if ov.get("emission_strength") is not None and "Emission Strength" in bsdf.inputs:
                    bsdf.inputs["Emission Strength"].default_value = max(0.0, float(ov["emission_strength"]))
                if ov.get("opacity") is not None and "Alpha" in bsdf.inputs:
                    alpha_v = max(0.0, min(1.0, float(ov["opacity"])))
                    bsdf.inputs["Alpha"].default_value = alpha_v
                if ov.get("texture_path") or (ov.get("bump_strength") or 0.0) > 0.001:
                    _attach_surface_texture_and_bump(
                        nt, bsdf, tint,
                        texture_path=ov.get("texture_path"),
                        repeat=ov.get("repeat"),
                        offset=ov.get("offset"),
                        bump_strength=float(ov.get("bump_strength") or 0.0),
                    )


def _apply_paper_collage_style(
    meshes: list,
    max_dim: float,
    accent: str = "hot_red",
    materials_cfg: dict | None = None,
) -> None:
    mc = materials_cfg or {}
    # Design freedom: NEVER silently recolor GLB materials!
    keep_original = bool(mc.get("keep_original", True))
    override_palette = bool(mc.get("override_palette", False))
    roughness = mc.get("roughness")
    tex_path = mc.get("texture_path")
    tex_scale = float(mc.get("texture_scale", 1.0))
    repeat = mc.get("repeat")
    offset = mc.get("offset")
    bump_strength = float(mc.get("bump_strength", 0.0))

    if keep_original and not override_palette and roughness is None and not tex_path and bump_strength <= 0.001:
        return

    newsprint_rgba = _hex_to_linear_rgba(mc.get("newsprint"), PAPER_COLLAGE_PALETTE["newsprint"])
    halftone_rgba = _hex_to_linear_rgba(mc.get("halftone_gray"), PAPER_COLLAGE_PALETTE["halftone"])
    hot_red_rgba = _hex_to_linear_rgba(mc.get("hot_red"), PAPER_COLLAGE_PALETTE.get(accent, PAPER_COLLAGE_PALETTE["hot_red"]))
    mustard_rgba = _hex_to_linear_rgba(mc.get("mustard"), PAPER_COLLAGE_PALETTE["mustard"])
    palette_cycle = [newsprint_rgba, halftone_rgba, mustard_rgba, hot_red_rgba]

    for idx, obj in enumerate(meshes):
        if obj.name.startswith("__"):
            continue
        if not obj.data.materials and override_palette:
            obj.data.materials.append(
                _make_matte_collage_material(
                    f"__Collage_{idx}__",
                    palette_cycle[idx % len(palette_cycle)],
                    roughness=float(roughness if roughness is not None else 0.92),
                    texture_path=tex_path,
                    texture_scale=tex_scale,
                    bump_strength=bump_strength,
                )
            )
            continue
        for mat in list(obj.data.materials):
            if mat is None or not mat.use_nodes or not mat.node_tree:
                continue
            for node in mat.node_tree.nodes:
                if node.type != "BSDF_PRINCIPLED":
                    continue
                if roughness is not None:
                    node.inputs["Roughness"].default_value = max(0.0, min(1.0, float(roughness)))
                if override_palette and not keep_original and not node.inputs["Base Color"].is_linked:
                    bc = node.inputs["Base Color"].default_value
                    lum = 0.2126 * bc[0] + 0.7152 * bc[1] + 0.0722 * bc[2]
                    sat = max(bc[0], bc[1], bc[2]) - min(bc[0], bc[1], bc[2])
                    if sat > 0.18:
                        if bc[0] > bc[1] and bc[0] > bc[2]:
                            tint = hot_red_rgba if bc[1] < 0.4 else mustard_rgba
                        else:
                            tint = tuple(bc)
                    elif lum > 0.45:
                        tint = newsprint_rgba
                    else:
                        tint = halftone_rgba
                    node.inputs["Base Color"].default_value = tint
                else:
                    tint = tuple(node.inputs["Base Color"].default_value)
                if tex_path or bump_strength > 0.001:
                    _attach_surface_texture_and_bump(
                        mat.node_tree, node, tint,
                        texture_path=tex_path,
                        texture_scale=tex_scale,
                        repeat=repeat,
                        offset=offset,
                        bump_strength=bump_strength,
                    )


def _enable_freestyle_ink_edges(width: int, ink_cfg: dict | None = None) -> None:
    ic = ink_cfg or {}
    if not ic.get("enabled", True):
        return
    thickness_px = float(ic.get("thickness_px", 0.0) or 0.0)
    if thickness_px <= 0.0:
        return
    ink_rgba = _hex_to_linear_rgba(ic.get("color"), PAPER_COLLAGE_PALETTE["ink_black"])

    scene = bpy.context.scene
    scene.render.use_freestyle = True
    scene.render.line_thickness_mode = "ABSOLUTE"
    # Scale comfortably for 1080p vertical hero framing
    thickness = max(1.0, round(thickness_px * (float(width) / 1080.0) * 1.4, 2))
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
        lst.color = ink_rgba[:3]
        lst.thickness = thickness
        lst.alpha = 0.96


def _add_ground_plane(
    center: Vector,
    size: Vector,
    max_dim: float,
    transparent: bool,
    style: str,
    engine: str,
    ground_cfg: dict | None = None,
    bg_grain: float = 0.0,
    bg_color_hex: str = "#121418",
) -> None:
    gc = ground_cfg or {}
    if not gc.get("enabled", True):
        return
    g_mode = str(gc.get("mode") or "none").strip().lower()
    if g_mode == "none":
        return

    scene = bpy.context.scene
    offset_z = float(gc.get("offset_z", 0.0) or 0.0)
    ground_z = center.z - size.z * 0.5 - 0.001 + offset_z
    plane_size = max(40.0, max_dim * 80.0)
    g_color = _hex_to_linear_rgba(gc.get("color"), _hex_to_linear_rgba(bg_color_hex, PAPER_COLLAGE_PALETTE["newsprint"]))
    g_roughness = max(0.0, min(1.0, float(gc.get("roughness", 0.92))))
    shadow_strength = max(0.0, min(1.0, float(gc.get("shadow_strength", 0.45))))

    if g_mode == "shadow_catcher":
        if (engine or "eevee").strip().lower() == "cycles":
            bpy.ops.mesh.primitive_plane_add(size=plane_size, location=(center.x, center.y, ground_z))
            plane = bpy.context.active_object
            plane.name = "__ReelsGroundShadow__"
            plane.is_shadow_catcher = True
            mat = _make_matte_collage_material("__GroundShadowMat__", g_color, roughness=g_roughness)
            plane.data.materials.append(mat)
            return
        # In Eevee: skip opaque slab on transparent backgrounds (keeps true alpha).
        # On opaque backgrounds, render a seamless shadow-only catcher matched to background color.
        if transparent:
            return
        bg_rgba = _hex_to_linear_rgba(bg_color_hex, g_color)
        bpy.ops.mesh.primitive_plane_add(size=plane_size, location=(center.x, center.y, ground_z))
        plane = bpy.context.active_object
        plane.name = "__ReelsGroundShadow__"
        mat = bpy.data.materials.new(name="__GroundEeveeCatcher__")
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
        diff.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        s2r = nt.nodes.new("ShaderNodeShaderToRGB")
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ramp.color_ramp.elements[1].position = 0.65
        ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        shadow_rgba = tuple(max(0.0, c * (1.0 - 0.85 * shadow_strength)) for c in bg_rgba[:3]) + (1.0,)
        mix.inputs["A"].default_value = shadow_rgba
        mix.inputs["B"].default_value = bg_rgba
        emit = nt.nodes.new("ShaderNodeEmission")
        emit.inputs["Strength"].default_value = 1.0
        nt.links.new(diff.outputs["BSDF"], s2r.inputs["Shader"])
        nt.links.new(s2r.outputs["Color"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], mix.inputs["Factor"])
        nt.links.new(mix.outputs["Result"], emit.inputs["Color"])
        nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
        plane.data.materials.append(mat)
        return

    bpy.ops.mesh.primitive_plane_add(size=plane_size, location=(center.x, center.y, ground_z))
    plane = bpy.context.active_object
    plane.name = "__ReelsGroundShadow__"
    mat = bpy.data.materials.new(name="__GroundSurfaceMat__")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = g_roughness
    bsdf.inputs["Metallic"].default_value = 0.0
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.04

    if bg_grain and bg_grain > 0.005:
        tc = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 26.0
        noise.inputs["Detail"].default_value = 7.0
        noise.inputs["Roughness"].default_value = 0.65
        spread = 0.08 * bg_grain
        dark = tuple(max(0.0, c * (1.0 - spread)) for c in g_color[:3]) + (1.0,)
        light = tuple(min(1.0, c * (1.0 + spread * 0.6)) for c in g_color[:3]) + (1.0,)
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.25
        ramp.color_ramp.elements[0].color = dark
        ramp.color_ramp.elements[1].position = 0.80
        ramp.color_ramp.elements[1].color = light
        nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = g_color

    if g_mode == "paper_plane" and "Emission Color" in bsdf.inputs and "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = g_color
        bsdf.inputs["Emission Strength"].default_value = max(0.0, 0.22 * (1.0 - shadow_strength * 0.4))

    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    plane.data.materials.append(mat)


def _create_structured_light(
    name: str,
    cfg: dict,
    center: Vector,
    dist: float,
    default_loc: Vector,
    base_area_energy: float,
) -> bpy.types.Object | None:
    if not cfg.get("enabled", True):
        return None
    intensity = max(0.0, float(cfg.get("intensity", 1.0)))
    if intensity <= 0.0:
        return None
    ltype = str(cfg.get("type") or "area").strip().upper()
    if ltype not in ("SUN", "POINT", "SPOT", "AREA"):
        ltype = "AREA"
    color = _hex_to_linear_rgba(cfg.get("color"), (1.0, 1.0, 1.0, 1.0))[:3]
    shadow_on = bool(cfg.get("shadow", True))
    softness = max(0.0, min(1.0, float(cfg.get("shadow_softness", 0.5))))

    ldata = bpy.data.lights.new(name, type=ltype)
    ldata.color = color
    if hasattr(ldata, "use_shadow"):
        ldata.use_shadow = shadow_on
    if ltype == "SUN":
        ldata.energy = 3.2 * intensity
        if hasattr(ldata, "angle"):
            ldata.angle = math.radians(0.5 + 14.0 * softness)
    elif ltype == "POINT":
        ldata.energy = base_area_energy * intensity
        if hasattr(ldata, "shadow_soft_size"):
            ldata.shadow_soft_size = dist * (0.04 + 0.35 * softness)
    elif ltype == "SPOT":
        ldata.energy = base_area_energy * 1.35 * intensity
        if hasattr(ldata, "shadow_soft_size"):
            ldata.shadow_soft_size = dist * (0.04 + 0.35 * softness)
        if hasattr(ldata, "spot_size"):
            ldata.spot_size = math.radians(52.0)
        if hasattr(ldata, "spot_blend"):
            ldata.spot_blend = 0.35
    else:
        ldata.energy = base_area_energy * intensity
        ldata.size = dist * (0.14 + 0.55 * softness)

    lobj = bpy.data.objects.new(name, ldata)
    bpy.context.scene.collection.objects.link(lobj)

    pos = cfg.get("position")
    direction = cfg.get("direction")
    if isinstance(pos, (list, tuple)) and len(pos) == 3:
        lobj.location = Vector((float(pos[0]), float(pos[1]), float(pos[2])))
    elif isinstance(direction, (list, tuple)) and len(direction) == 3:
        dv = Vector((float(direction[0]), float(direction[1]), float(direction[2])))
        if dv.length < 1e-4:
            dv = Vector((1.0, -1.0, 0.5))
        lobj.location = center + dv.normalized() * (dist * 1.5)
    else:
        lobj.location = default_loc
    lobj.rotation_euler = (center - lobj.location).to_track_quat("-Z", "Y").to_euler()
    return lobj


def _setup_lighting_and_world(
    transparent: bool,
    style: str,
    center: Vector,
    max_dim: float,
    bg_cfg: dict | None = None,
    lighting_cfg: dict | None = None,
    ground_cfg: dict | None = None,
) -> None:
    scene = bpy.context.scene
    bc = bg_cfg or {}
    lc = lighting_cfg or {}
    gc = ground_cfg or {}

    bg_mode = str(bc.get("mode") or ("transparent" if transparent else "solid")).strip().lower()
    bg_color = _hex_to_linear_rgba(bc.get("color"), PAPER_COLLAGE_PALETTE["newsprint"] if style == "paper-collage-3d" else (0.008, 0.009, 0.012, 1.0))
    bg_color_end = _hex_to_linear_rgba(bc.get("color_end"), (0.01, 0.01, 0.012, 1.0))
    grad_dir = str(bc.get("gradient_direction") or "vertical").strip().lower()
    bg_grain = max(0.0, min(1.0, float(bc.get("grain", 0.0))))
    bg_vignette = max(0.0, min(1.0, float(bc.get("vignette", 0.0))))
    bg_tex_path = bc.get("texture_path")

    ambient_cfg = lc.get("ambient") if isinstance(lc.get("ambient"), dict) else {}
    env_intensity = max(0.0, min(10.0, float(lc.get("environment_intensity", bc.get("environment_strength", ambient_cfg.get("intensity", 0.15))))))
    ambient_color = _hex_to_linear_rgba(ambient_cfg.get("color"), bg_color if style == "paper-collage-3d" else (1.0, 1.0, 1.0, 1.0))
    key_angle_deg = float(lc.get("key_angle_deg", 35.0))
    lit_preset = str(lc.get("preset") or ("paper_collage_key" if style == "paper-collage-3d" else "neutral")).strip().lower()
    shadow_softness = max(0.0, min(1.0, float(gc.get("shadow_softness", 0.6))))

    world = bpy.data.worlds.get("ReelsWorld") or bpy.data.worlds.new("ReelsWorld")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    env_bg = nt.nodes.new("ShaderNodeBackground")
    cam_bg = nt.nodes.new("ShaderNodeBackground")
    cam_bg.inputs["Strength"].default_value = 1.0

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    color_out_socket = None

    if bg_mode == "hdri_asset" and bg_tex_path and os.path.isfile(bg_tex_path):
        env_tex = nt.nodes.new("ShaderNodeTexEnvironment")
        env_tex.image = bpy.data.images.load(bg_tex_path, check_existing=True)
        nt.links.new(tex_coord.outputs["Generated"], env_tex.inputs["Vector"])
        nt.links.new(env_tex.outputs["Color"], env_bg.inputs["Color"])
        env_bg.inputs["Strength"].default_value = env_intensity
        color_out_socket = env_tex.outputs["Color"]
    else:
        env_bg.inputs["Color"].default_value = ambient_color
        env_bg.inputs["Strength"].default_value = env_intensity
        if bg_mode == "image_asset" and bg_tex_path and os.path.isfile(bg_tex_path):
            tex_img = nt.nodes.new("ShaderNodeTexImage")
            tex_img.image = bpy.data.images.load(bg_tex_path, check_existing=True)
            tex_img.extension = "EXTEND"
            nt.links.new(tex_coord.outputs["Window"], tex_img.inputs["Vector"])
            color_out_socket = tex_img.outputs["Color"]
        elif bg_mode == "gradient":
            sep = nt.nodes.new("ShaderNodeSeparateXYZ")
            nt.links.new(tex_coord.outputs["Window"], sep.inputs["Vector"])
            if grad_dir == "radial":
                mapping = nt.nodes.new("ShaderNodeMapping")
                mapping.inputs["Location"].default_value = (-0.5, -0.5, 0.0)
                mapping.inputs["Scale"].default_value = (1.8, 1.8, 1.0)
                grad = nt.nodes.new("ShaderNodeTexGradient")
                grad.gradient_type = "QUADRATIC_SPHERE"
                nt.links.new(tex_coord.outputs["Window"], mapping.inputs["Vector"])
                nt.links.new(mapping.outputs["Vector"], grad.inputs["Vector"])
                fac_sock = grad.outputs["Fac"]
            else:
                fac_sock = sep.outputs["X"] if grad_dir == "horizontal" else sep.outputs["Y"]
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].position = 0.0
            ramp.color_ramp.elements[0].color = bg_color_end
            ramp.color_ramp.elements[1].position = 1.0
            ramp.color_ramp.elements[1].color = bg_color
            nt.links.new(fac_sock, ramp.inputs["Fac"])
            color_out_socket = ramp.outputs["Color"]
        elif bg_mode == "newsprint" and bg_grain > 0.005:
            noise = nt.nodes.new("ShaderNodeTexNoise")
            noise.inputs["Scale"].default_value = 46.0
            noise.inputs["Detail"].default_value = 8.0
            noise.inputs["Roughness"].default_value = 0.68
            spread = 0.08 * bg_grain
            dark = tuple(max(0.0, c * (1.0 - spread)) for c in bg_color[:3]) + (1.0,)
            light = tuple(min(1.0, c * (1.0 + spread * 0.55)) for c in bg_color[:3]) + (1.0,)
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].position = 0.22
            ramp.color_ramp.elements[0].color = dark
            ramp.color_ramp.elements[1].position = 0.82
            ramp.color_ramp.elements[1].color = light
            nt.links.new(tex_coord.outputs["Window"], noise.inputs["Vector"])
            nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
            color_out_socket = ramp.outputs["Color"]
        else:
            cam_bg.inputs["Color"].default_value = bg_color

    # Optional explicit grain on solid/gradient when agent asks for grain > 0
    if bg_mode in ("solid", "gradient") and bg_grain > 0.005:
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 95.0
        noise.inputs["Detail"].default_value = 6.0
        mix_g = nt.nodes.new("ShaderNodeMix")
        mix_g.data_type = "RGBA"
        mix_g.blend_type = "SOFT_LIGHT"
        mix_g.inputs["Factor"].default_value = min(0.5, 0.35 * bg_grain)
        if color_out_socket is not None:
            nt.links.new(color_out_socket, mix_g.inputs["A"])
        else:
            mix_g.inputs["A"].default_value = bg_color
        nt.links.new(tex_coord.outputs["Window"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Color"], mix_g.inputs["B"])
        color_out_socket = mix_g.outputs["Result"]

    if bg_vignette > 0.005:
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.inputs["Location"].default_value = (-0.5, -0.5, 0.0)
        mapping.inputs["Scale"].default_value = (1.6, 1.6, 1.0)
        grad = nt.nodes.new("ShaderNodeTexGradient")
        grad.gradient_type = "QUADRATIC_SPHERE"
        vramp = nt.nodes.new("ShaderNodeValToRGB")
        dark_v = tuple(max(0.0, c * (1.0 - 0.55 * bg_vignette)) for c in bg_color[:3]) + (1.0,)
        vramp.color_ramp.elements[0].position = 0.0
        vramp.color_ramp.elements[0].color = dark_v
        vramp.color_ramp.elements[1].position = 0.72
        vramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        mix_v = nt.nodes.new("ShaderNodeMix")
        mix_v.data_type = "RGBA"
        mix_v.blend_type = "MULTIPLY"
        mix_v.inputs["Factor"].default_value = 1.0
        if color_out_socket is not None:
            nt.links.new(color_out_socket, mix_v.inputs["A"])
        else:
            mix_v.inputs["A"].default_value = bg_color
        nt.links.new(tex_coord.outputs["Window"], mapping.inputs["Vector"])
        nt.links.new(mapping.outputs["Vector"], grad.inputs["Vector"])
        nt.links.new(grad.outputs["Fac"], vramp.inputs["Fac"])
        nt.links.new(vramp.outputs["Color"], mix_v.inputs["B"])
        color_out_socket = mix_v.outputs["Result"]

    if color_out_socket is not None:
        nt.links.new(color_out_socket, cam_bg.inputs["Color"])

    lp = nt.nodes.new("ShaderNodeLightPath")
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Camera Ray"], mix_sh.inputs["Fac"])
    nt.links.new(env_bg.outputs["Background"], mix_sh.inputs[1])
    nt.links.new(cam_bg.outputs["Background"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    # Standard view transform preserves exact requested hex colors for opaque backgrounds
    if bg_mode in ("newsprint", "solid", "gradient", "image_asset"):
        try:
            scene.view_settings.view_transform = "Standard"
            scene.view_settings.look = "None"
            scene.view_settings.exposure = 0.0
        except Exception:
            pass

    scene.render.film_transparent = bool(transparent)

    dist = max(2.5, max_dim * 2.5)
    preset_mult = {
        "neutral": (1.0, 1.1, 0.65),
        "paper_collage_key": (1.0, 1.0, 0.52),
        "soft_archival": (0.85, 1.5, 0.72),
        "dramatic_side": (1.25, 0.55, 0.34),
        "flat_doc": (0.75, 1.8, 0.88),
    }.get(lit_preset, (1.0, 1.0, 0.52))

    ang_rad = math.radians(key_angle_deg)
    key_radius = dist * 1.48
    default_key_loc = center + Vector((
        math.sin(ang_rad) * key_radius,
        -math.cos(ang_rad) * key_radius,
        dist * preset_mult[2],
    ))
    default_fill_loc = center + Vector((
        -math.sin(ang_rad) * dist * 1.25,
        -math.cos(ang_rad) * dist * 0.45,
        dist * 0.58,
    ))
    default_rim_loc = center + Vector((
        -math.sin(ang_rad) * dist * 0.8,
        math.cos(ang_rad) * dist * 1.35,
        dist * 0.75,
    ))

    key_cfg = lc.get("key") if isinstance(lc.get("key"), dict) else {
        "enabled": True, "type": "area", "intensity": float(lc.get("key_strength", 1.0)),
        "color": "#FFF5E0" if style == "paper-collage-3d" else "#FFFFFF",
        "shadow": True, "shadow_softness": shadow_softness,
    }
    fill_cfg = lc.get("fill") if isinstance(lc.get("fill"), dict) else {
        "enabled": True, "type": "area", "intensity": float(lc.get("fill_strength", 0.25)),
        "color": "#F0F2F8", "shadow": False, "shadow_softness": 0.9,
    }
    rim_cfg = lc.get("rim") if isinstance(lc.get("rim"), dict) else {"enabled": False}

    _create_structured_light("KeyLight", key_cfg, center, dist, default_key_loc, 210.0 * preset_mult[0] * (dist / 2.5) ** 2)
    _create_structured_light("FillLight", fill_cfg, center, dist, default_fill_loc, 128.0 * (dist / 2.5) ** 2)
    _create_structured_light("RimLight", rim_cfg, center, dist, default_rim_loc, 180.0 * (dist / 2.5) ** 2)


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
    camera_cfg: dict | None = None,
) -> bpy.types.Object:
    cc = camera_cfg or {}
    dist_scale = max(0.15, min(5.0, float(cc.get("distance_scale", 1.0))))
    focal_mm = max(12.0, min(200.0, float(cc.get("focal_length_mm", 50.0))))
    fov_deg = cc.get("fov_deg")
    fit_margin = cc.get("fit_margin")
    explicit_radius = cc.get("radius")
    explicit_height = cc.get("height")
    start_angle_deg = cc.get("start_angle_deg")
    end_angle_deg = cc.get("end_angle_deg")
    easing = str(cc.get("easing") or ("linear" if (camera_preset or "turntable") == "turntable" else "ease_in_out")).strip().lower()

    scene = bpy.context.scene
    cam_data = bpy.data.cameras.new("ReelsCamera")
    if fov_deg is not None:
        cam_data.lens_unit = "FOV"
        cam_data.angle = math.radians(max(5.0, min(120.0, float(fov_deg))))
    else:
        cam_data.lens = focal_mm
    cam_obj = bpy.data.objects.new("ReelsCamera", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    aspect = scene.render.resolution_x / max(1, scene.render.resolution_y)
    tgt_raw_cfg = cc.get("target")
    look_target = Vector((float(tgt_raw_cfg[0]), float(tgt_raw_cfg[1]), float(tgt_raw_cfg[2]))) if (isinstance(tgt_raw_cfg, (list, tuple)) and len(tgt_raw_cfg) == 3) else center

    if explicit_radius is not None:
        base_dist = float(explicit_radius)
    elif fit_margin is not None:
        # Automatic framing distance from bounding box and actual FOV (works cleanly for portrait & landscape)
        if aspect < 1.0:
            cam_data.sensor_fit = "VERTICAL"
            fov_y = cam_data.angle if fov_deg is not None else 2.0 * math.atan(cam_data.sensor_width / (2.0 * cam_data.lens))
            fov_x = 2.0 * math.atan(math.tan(fov_y * 0.5) * max(0.01, aspect))
        else:
            cam_data.sensor_fit = "HORIZONTAL"
            fov_x = cam_data.angle if fov_deg is not None else 2.0 * math.atan(cam_data.sensor_width / (2.0 * cam_data.lens))
            fov_y = 2.0 * math.atan(math.tan(fov_x * 0.5) / max(0.01, aspect))
        margin_mult = 1.0 + max(0.0, float(fit_margin))
        half_w = math.hypot(size.x, size.y) * 0.5
        half_h = size.z * 0.5
        dist_v = (half_h * margin_mult) / max(0.05, math.tan(fov_y * 0.5))
        dist_h = (half_w * margin_mult) / max(0.05, math.tan(fov_x * 0.5))
        # Add half-depth so the front corners don't clip closer than the center plane
        base_dist = (max(dist_v, dist_h) + half_w * 0.45) * dist_scale
    else:
        base_dist = max_dim * (1.85 if aspect < 1.0 else 1.55) * dist_scale

    elev_base = float(explicit_height) if explicit_height is not None else 0.26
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
            loc_raw = kf.get("location") or [0.0, -base_dist, base_dist * elev_base]
            tgt_raw = kf.get("target") or [look_target.x, look_target.y, look_target.z]
            loc = Vector((float(loc_raw[0]), float(loc_raw[1]), float(loc_raw[2])))
            tgt = Vector((float(tgt_raw[0]), float(tgt_raw[1]), float(tgt_raw[2])))
            _set_cam(frame, loc, tgt, kf.get("lens"))
    elif preset == "push-in":
        _set_cam(1, look_target + Vector((0.35 * base_dist, -base_dist * 1.15, elev_base * base_dist)), look_target)
        _set_cam(total_frames, look_target + Vector((0.12 * base_dist, -base_dist * 0.68, (elev_base * 0.55) * base_dist)), look_target)
    elif preset == "cutaway-reveal":
        _set_cam(1, look_target + Vector((base_dist * 0.9, -base_dist * 0.9, base_dist * 0.55)), look_target + Vector((0, 0, size.z * 0.18)))
        _set_cam(max(2, total_frames // 2), look_target + Vector((0.0, -base_dist * 0.82, base_dist * 0.12)), look_target)
        _set_cam(total_frames, look_target + Vector((-base_dist * 0.55, -base_dist * 0.78, -base_dist * 0.05)), look_target - Vector((0, 0, size.z * 0.08)))
    elif preset == "orbit":
        a0 = math.radians(float(start_angle_deg)) if start_angle_deg is not None else -math.pi * 0.45
        a1 = math.radians(float(end_angle_deg)) if end_angle_deg is not None else a0 + math.pi * 1.25
        for step in range(5):
            frac = step / 4.0
            frame = max(1, min(total_frames, int(round(1 + frac * (total_frames - 1)))))
            ang = a0 + frac * (a1 - a0)
            elev = elev_base + 0.14 * math.sin(frac * math.pi)
            loc = look_target + Vector((math.sin(ang) * base_dist, -math.cos(ang) * base_dist, elev * base_dist))
            _set_cam(frame, loc, look_target)
    else:
        a0 = math.radians(float(start_angle_deg)) if start_angle_deg is not None else 0.0
        a1 = math.radians(float(end_angle_deg)) if end_angle_deg is not None else a0 + math.pi * 2.0
        steps = 9
        for step in range(steps):
            frac = step / float(steps - 1)
            frame = max(1, min(total_frames, int(round(1 + frac * (total_frames - 1)))))
            ang = a0 + frac * (a1 - a0)
            loc = look_target + Vector((math.sin(ang) * base_dist, -math.cos(ang) * base_dist, elev_base * base_dist))
            _set_cam(frame, loc, look_target)

    if cam_obj.animation_data and cam_obj.animation_data.action:
        act = cam_obj.animation_data.action
        fcurves = getattr(act, "fcurves", [])
        interp = "LINEAR" if easing == "linear" else "BEZIER"
        for fc in fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = interp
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
    bg_cfg = spec.get("background") if isinstance(spec.get("background"), dict) else {}
    ground_cfg = spec.get("ground") if isinstance(spec.get("ground"), dict) else {}
    materials_cfg = spec.get("materials") if isinstance(spec.get("materials"), dict) else {}
    lighting_cfg = spec.get("lighting") if isinstance(spec.get("lighting"), dict) else {}
    ink_cfg = spec.get("ink_edges") if isinstance(spec.get("ink_edges"), dict) else {}
    camera_cfg = spec.get("camera") if isinstance(spec.get("camera"), dict) else {}
    if camera_cfg.get("preset"):
        camera_preset = str(camera_cfg["preset"]).strip().lower()
    if bg_cfg.get("mode"):
        transparent = str(bg_cfg["mode"]).strip().lower() == "transparent"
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

    if meshes:
        if style == "paper-collage-3d":
            _apply_paper_collage_style(meshes, max_dim, accent=accent, materials_cfg=materials_cfg)
        elif materials_cfg.get("roughness") is not None or materials_cfg.get("texture_path") or (materials_cfg.get("bump_strength") or 0.0) > 0.001 or materials_cfg.get("override_palette"):
            _apply_paper_collage_style(meshes, max_dim, accent=accent, materials_cfg=materials_cfg)
        _apply_material_overrides(meshes, materials_cfg=materials_cfg)

    if meshes and ink_cfg.get("enabled", style == "paper-collage-3d"):
        _enable_freestyle_ink_edges(width, ink_cfg=ink_cfg)

    if meshes:
        _add_ground_plane(
            center,
            size,
            max_dim,
            transparent=transparent,
            style=style,
            engine=engine,
            ground_cfg=ground_cfg,
            bg_grain=float(bg_cfg.get("grain", 0.0)),
            bg_color_hex=str(bg_cfg.get("color") or "#121418"),
        )

    _setup_lighting_and_world(
        transparent,
        style,
        center,
        max_dim,
        bg_cfg=bg_cfg,
        lighting_cfg=lighting_cfg,
        ground_cfg=ground_cfg,
    )
    _configure_engine(engine, samples, width, height, fps, total_frames)
    cam_obj = _animate_camera(
        camera_preset,
        center,
        size,
        max_dim,
        total_frames,
        camera_keyframes=camera_keyframes,
        camera_cfg=camera_cfg,
    )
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
