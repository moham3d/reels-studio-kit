"""Unit tests for the 3D Creations Lane (blender_3d_renderer + chrome_overlay_renderer)."""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import blender_3d_renderer as b3d
import chrome_overlay_renderer as cor


def test_list_and_resolve_legacy_flat_glb():
    assets = b3d.list_3d_assets()
    slugs = {a["slug"] for a in assets}
    assert "brass_astrolabe" in slugs
    flat = next(a for a in assets if a["slug"] == "brass_astrolabe")
    assert flat["layout"] == "flat"
    path = b3d.resolve_asset_model_path("brass_astrolabe")
    assert path.endswith("brass_astrolabe.glb")
    assert os.path.isfile(path)


def test_manifest_asset_register_and_resolve(tmp_path):
    dummy_glb = tmp_path / "src.glb"
    dummy_glb.write_bytes(b"glTFdummy")
    dummy_sculta = tmp_path / "src.sculta"
    dummy_sculta.write_text("box(1,1,1)\n", encoding="utf-8")

    manifest = b3d.register_3d_asset(
        "test_prop",
        name="Test Prop",
        glb_path=str(dummy_glb),
        source_path=str(dummy_sculta),
        tags=["archival", "smoke"],
        dimensions={"width": 1.0, "height": 1.0, "depth": 1.0},
        models_dir=str(tmp_path / "models"),
    )
    assert manifest["slug"] == "test_prop"
    assert manifest["default_style"] == "paper-collage-3d"
    assert os.path.isfile(tmp_path / "models" / "test_prop" / "manifest.json")

    resolved = b3d.resolve_asset_model_path("test_prop", models_dir=str(tmp_path / "models"))
    assert resolved.endswith("test_prop/test_prop.glb")


def test_validate_3d_spec_rejects_bad_inputs():
    bad_engine = b3d.validate_3d_spec({"engine": "unreal", "model": "brass_astrolabe"})
    assert bad_engine["ok"] is False
    assert any(e["code"] == "INVALID_3D_SPEC" for e in bad_engine["errors"])

    bad_preset = b3d.validate_3d_spec({"engine": "three", "camera_preset": "warp", "model": "brass_astrolabe"})
    assert bad_preset["ok"] is False

    missing_model = b3d.validate_3d_spec({"engine": "three", "model": "nonexistent_slug_xyz"})
    assert missing_model["ok"] is False
    assert any(e["code"] == "MODEL_NOT_FOUND" for e in missing_model["errors"])


def test_validate_3d_spec_accepts_archival_obelisk():
    res_three = b3d.validate_3d_spec({
        "engine": "three",
        "model": "archival_obelisk",
        "style": "paper-collage-3d",
        "camera_preset": "turntable",
        "output_mode": "overlay",
        "fps": 60,
    })
    assert res_three["ok"] is True
    assert res_three["resolved"]["fps"] == 60
    assert res_three["resolved"]["model_path"].endswith("archival_obelisk.glb")

    # chrome_overlay_renderer must also resolve the manifest-backed folder asset
    local_path, sha = cor.resolve_local_model("archival_obelisk")
    assert local_path and local_path.endswith("archival_obelisk.glb")
    assert sha and len(sha) == 64


def test_blender_binary_is_discovered():
    bb = b3d.resolve_blender_bin()
    assert bb is not None and os.path.isfile(bb)


def test_get_3d_guide():
    guide = b3d.get_3d_guide()
    assert guide["ok"] is True
    assert guide["default_fps"] == 60
    assert "get_3d_guide" in guide["endpoints"]["guide"]
    assert "turntable" in guide["valid_values"]["camera_presets"]
    assert "newsprint" in guide["paper_collage_palette"]["sculta_rgb"]
    assert len(guide["sculta_workflow"]) >= 4
    for section in ("background", "ground", "materials", "lighting", "ink_edges", "camera"):
        assert section in guide["render_options"]


def test_visual_spec_defaults_and_strict_validation(tmp_path):
    # 1. Default paper-collage-3d broll: newsprint bg, keep_original=True, NO hidden grain/vignette
    ok_broll = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "style": "paper-collage-3d",
        "output_mode": "broll",
    })
    assert ok_broll["ok"] is True
    r = ok_broll["resolved"]
    assert r["background"]["mode"] == "newsprint"
    assert r["background"]["color"] == "#E8DEC8"
    assert r["background"]["grain"] == 0.0
    assert r["background"]["vignette"] == 0.0
    assert r["materials"]["keep_original"] is True
    assert r["materials"]["override_palette"] is False
    assert r["ground"]["mode"] == "paper_plane"
    assert r["ink_edges"]["enabled"] is True

    # 1b. style='none' gives transparent bg, no ground, no outlines, GLB materials untouched
    ok_none = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "style": "none",
        "output_mode": "broll",
    })
    assert ok_none["ok"] is True
    rn = ok_none["resolved"]
    assert rn["background"]["mode"] == "transparent"
    assert rn["ground"]["mode"] == "none"
    assert rn["materials"]["keep_original"] is True
    assert rn["ink_edges"]["enabled"] is False
    assert rn["post"]["grain"] == 0.0
    assert rn["post"]["vignette"] == 0.0

    # 1c. Per-part material override + gradient + structured light + camera fit_margin
    ok_full = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "style": "paper-collage-3d",
        "background": {"mode": "gradient", "color": "#1E3A5F", "color_end": "#0B1120", "gradient_direction": "vertical"},
        "materials": {"overrides": [{"target": "shaft", "base_color": "#D49E2A", "roughness": 0.4, "metallic": 0.6}]},
        "lighting": {"key": {"type": "sun", "intensity": 1.4, "color": "#FFD49E", "shadow": True}, "rim": {"enabled": True, "intensity": 0.8}},
        "camera": {"preset": "orbit", "start_angle_deg": -30, "end_angle_deg": 60, "fit_margin": 0.12, "fov_deg": 35, "easing": "ease_in_out"},
    })
    assert ok_full["ok"] is True
    assert ok_full["resolved"]["background"]["mode"] == "gradient"
    assert ok_full["resolved"]["materials"]["overrides"][0]["base_color"] == "#D49E2A"
    assert ok_full["resolved"]["lighting"]["key"]["type"] == "sun"
    assert ok_full["resolved"]["camera"]["fit_margin"] == 0.12

    # 2. Unknown top-level field rejected by name
    bad_top = b3d.validate_3d_spec({"engine": "three", "model": "archival_obelisk", "bogus_field": 123})
    assert bad_top["ok"] is False
    assert any(e["code"] == "INVALID_3D_SPEC" and e.get("field") == "bogus_field" for e in bad_top["errors"])

    # 3. Unknown nested field rejected by name
    bad_nested = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "background": {"mode": "newsprint", "sparkle": True},
    })
    assert bad_nested["ok"] is False
    assert any(e["code"] == "INVALID_3D_SPEC" and e.get("field") == "background.sparkle" for e in bad_nested["errors"])

    # 4. Unknown texture_asset_id rejected by name
    bad_tex = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "background": {"mode": "image_asset", "texture_asset_id": "no_such_paper"},
        "materials": {"texture_asset_id": "no_such_grain"},
    })
    assert bad_tex["ok"] is False
    assert any(e.get("field") == "background.texture_asset_id" for e in bad_tex["errors"])
    assert any(e.get("field") == "materials.texture_asset_id" for e in bad_tex["errors"])

    # 5. URL and path traversal rejected
    bad_url = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "background": {"mode": "image_asset", "texture_asset_id": "https://evil.example/a.png"},
    })
    assert bad_url["ok"] is False
    assert any(e.get("field") == "background.texture_asset_id" for e in bad_url["errors"])

    bad_path = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "materials": {"texture_asset_id": "../../etc/passwd"},
    })
    assert bad_path["ok"] is False
    assert any(e.get("field") == "materials.texture_asset_id" for e in bad_path["errors"])

    # 6. Out-of-range numeric & bad hex rejected
    bad_vals = b3d.validate_3d_spec({
        "engine": "blender",
        "model": "archival_obelisk",
        "background": {"color": "gray", "grain": 2.5},
        "camera": {"distance_scale": 0.05},
    })
    assert bad_vals["ok"] is False
    fields = {e.get("field") for e in bad_vals["errors"]}
    assert {"background.color", "background.grain", "camera.distance_scale"}.issubset(fields)

    # 7. Registered texture asset in library resolves cleanly
    tex_dir = tmp_path / "textures" / "aged_newsprint"
    tex_dir.mkdir(parents=True)
    img_file = tex_dir / "aged_newsprint.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    (tex_dir / "manifest.json").write_text(
        json.dumps({"slug": "aged_newsprint", "files": {"texture": "aged_newsprint/aged_newsprint.png"}}),
        encoding="utf-8",
    )
    ok_tex = b3d.validate_3d_spec(
        {
            "engine": "blender",
            "model": "archival_obelisk",
            "background": {"mode": "image_asset", "texture_asset_id": "aged_newsprint"},
        },
        textures_dir=str(tmp_path / "textures"),
    )
    assert ok_tex["ok"] is True
    assert ok_tex["resolved"]["background"]["texture_path"].endswith("aged_newsprint.png")
