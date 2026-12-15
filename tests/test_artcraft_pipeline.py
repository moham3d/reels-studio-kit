"""Tests for the ArtCraft 1/2/3-stage pipeline and MCP/REST integration."""

import asyncio
import json
import os

import artcraft_renderer
import reels_routes


def test_artcraft_clis_available():
    status = artcraft_renderer.verify_artcraft_clis()
    assert status["vectorcraft"]["ok"] is True
    assert status["anicraft"]["ok"] is True
    assert status["effectcraft"]["ok"] is True


def test_artcraft_guide_and_live_discovery():
    guide = artcraft_renderer.guide_payload(tool="anicraft", filter_str="file.import")
    assert "pipeline_routes" in guide
    assert "critical_syntax_gotchas" in guide
    assert guide["live_commands"]["tool"] == "anicraft"
    assert guide["live_commands"]["returned"] >= 1


def test_artcraft_mcp_and_capabilities_registered():
    names = {t["name"] for t in reels_routes.MCP_TOOLS_SPEC}
    assert "craft_animated_element" in names
    assert "get_artcraft_guide" in names

    ro = next(t for t in reels_routes.MCP_TOOLS_SPEC if t["name"] == "render_overlay")
    assert "artcraft" in ro["inputSchema"]["properties"]["engine"]["enum"]

    assert "artcraft" in reels_routes.SERVER_CAPABILITIES
    resp = asyncio.run(reels_routes.api_artcraft_guide())
    data = json.loads(resp.body.decode("utf-8"))
    assert data["ok"] is True
    assert "prores" in data["supported_output_formats"]


def test_artcraft_vector_to_lottie_and_prores_end_to_end(tmp_path):
    vc_steps = [
        {"command": "shape.rectangle", "params": {"x": 156, "y": 156, "width": 200, "height": 200, "radius": 24}},
        {"command": "paint.setFill", "params": {"color": "#F59E0B", "opacity": 100}},
    ]
    ani_steps = [
        {"cmd": "timeline.insert_frame", "params": {"count": 29}},
    ]

    lottie_out = str(tmp_path / "badge.json")
    res_lottie = artcraft_renderer.render_artcraft_pipeline(
        output_path=lottie_out,
        output_format="lottie",
        width=512,
        height=512,
        fps=30,
        duration_sec=1.0,
        vectorcraft_steps=vc_steps,
        anicraft_steps=ani_steps,
    )
    assert res_lottie["stages"] == ["vectorcraft", "anicraft"]
    assert os.path.isfile(lottie_out) and os.path.getsize(lottie_out) > 100
    parsed = json.loads(open(lottie_out, encoding="utf-8").read())
    assert "layers" in parsed

    mov_out = str(tmp_path / "overlay.mov")
    qa_out = str(tmp_path / "qa_sheet.png")
    res_mov = artcraft_renderer.render_artcraft_pipeline(
        output_path=mov_out,
        output_format="prores",
        width=512,
        height=512,
        fps=30,
        duration_sec=1.0,
        vectorcraft_steps=vc_steps,
        anicraft_steps=ani_steps,
        qa_sheet_path=qa_out,
    )
    assert res_mov["stages"] == ["vectorcraft", "anicraft", "effectcraft"]
    assert res_mov["alpha_verified"] is True
    assert "yuva" in res_mov["pix_fmt"].lower()
    assert os.path.isfile(mov_out) and os.path.getsize(mov_out) > 1000
    assert os.path.isfile(qa_out) and os.path.getsize(qa_out) > 1000


def test_vector_library_and_vector_assets_pipeline(tmp_path):
    res = artcraft_renderer.list_vectors(q="compass", source="lucide")
    assert res["returned"] >= 1
    assert any(v["name"] == "lucide:compass" for v in res["vectors"])

    # Save and clean up custom SVG
    saved = artcraft_renderer.save_vector_svg("test_badge.svg", "<svg viewBox='0 0 24 24'><circle cx='12' cy='12' r='10'/></svg>")
    try:
        assert os.path.isfile(saved["path"])
        lottie_out = str(tmp_path / "compass.json")
        out = artcraft_renderer.render_artcraft_pipeline(
            output_path=lottie_out,
            output_format="lottie",
            width=256,
            height=256,
            fps=30,
            duration_sec=1.0,
            vector_assets=[{"name": "lucide:compass", "color": "#F59E0B"}],
            anicraft_steps=[{"cmd": "timeline.insert_frame", "params": {"count": 29}}],
        )
        assert out["stages"] == ["vector_library", "anicraft"]
        assert os.path.isfile(lottie_out) and os.path.getsize(lottie_out) > 100
    finally:
        if os.path.isfile(saved["path"]):
            os.remove(saved["path"])
