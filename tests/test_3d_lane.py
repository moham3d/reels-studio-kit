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
