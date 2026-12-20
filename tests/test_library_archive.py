"""Tests for temporary reversible archive of visual library items."""

import asyncio
import json
import os
import tempfile

import motion_lane_renderer as ml
import reels_mcp
import reels_media_routes
import reels_routes
import snippet_catalog


def _with_temp_library():
    tmp = tempfile.TemporaryDirectory()
    snippets_path = os.path.join(tmp.name, "custom_snippets.json")
    templates_path = os.path.join(tmp.name, "custom_motion_templates.json")
    overrides_path = os.path.join(tmp.name, "motion_style_overrides.json")

    sample_snippets = [
        {
            "id": "demo-probe",
            "title": "Demo Probe",
            "category": "diagrams",
            "description": "Probe snippet",
            "palette": "dark",
            "defaultProps": {"commands": [{"type": "circle", "cx": 500, "cy": 500, "r": 100}]},
        },
        {
            "id": "demo-keep",
            "title": "Demo Keep",
            "category": "diagrams",
            "description": "Keep snippet",
            "palette": "dark",
            "defaultProps": {"commands": [{"type": "circle", "cx": 500, "cy": 500, "r": 50}]},
        },
    ]
    sample_templates = {
        "tpl-archive": {
            "id": "tpl-archive",
            "name": "Tpl Archive",
            "style": "custom",
            "description": "Archive me",
            "css": ".a{}",
            "render_js": "stage.innerHTML='<div>a</div>';",
            "sample_beat": {"text": "test", "template": "tpl-archive", "start_sec": 0.0, "end_sec": 2.0},
            "preview_url": "/reels/templates-assets/motion_tpl-archive.png",
        },
        "tpl-keep": {
            "id": "tpl-keep",
            "name": "Tpl Keep",
            "style": "custom",
            "description": "Keep me",
            "css": ".b{}",
            "render_js": "stage.innerHTML='<div>b</div>';",
            "sample_beat": {"text": "keep", "template": "tpl-keep", "start_sec": 0.0, "end_sec": 2.0},
            "preview_url": "/reels/templates-assets/motion_tpl-keep.png",
        },
    }

    with open(snippets_path, "w", encoding="utf-8") as fh:
        json.dump(sample_snippets, fh, ensure_ascii=False, indent=2)
    with open(templates_path, "w", encoding="utf-8") as fh:
        json.dump(sample_templates, fh, ensure_ascii=False, indent=2)

    return tmp, snippets_path, templates_path, overrides_path


def test_archive_restore_custom_snippet_byte_identical():
    tmp, snippets_path, templates_path, overrides_path = _with_temp_library()
    orig_s = snippet_catalog._CUSTOM_SNIPPETS_PATH
    try:
        snippet_catalog._CUSTOM_SNIPPETS_PATH = snippets_path
        before_raw = open(snippets_path, "r", encoding="utf-8").read()

        # Archive via MCP tool
        res = asyncio.run(reels_mcp._dispatch_mcp_tool(
            "archive_library_item",
            {"kind": "custom_snippet", "id": "demo-probe", "reason": "wave-1"},
        ))
        assert res["archived"] is True
        assert res["kind"] == "custom_snippet"
        assert res["archive_reason"] == "wave-1"
        assert res["archived_at"]

        # Hidden from default list/search/categories
        default_list = asyncio.run(reels_mcp._dispatch_mcp_tool("list_custom_snippets", {}))
        assert [s["id"] for s in default_list["snippets"]] == ["demo-keep"]

        default_search = asyncio.run(reels_mcp._dispatch_mcp_tool("search_snippets", {"query": "demo-probe"}))
        assert default_search["total"] == 0

        # Visible with include_archived=true
        incl_list = asyncio.run(reels_mcp._dispatch_mcp_tool("list_custom_snippets", {"include_archived": True}))
        assert incl_list["count"] == 2
        flagged = {s["id"]: s for s in incl_list["snippets"]}["demo-probe"]
        assert flagged["archived"] is True
        assert flagged["archive_reason"] == "wave-1"
        assert flagged["archived_at"] == res["archived_at"]

        incl_search = asyncio.run(reels_mcp._dispatch_mcp_tool(
            "search_snippets", {"query": "demo-probe", "include_archived": True}
        ))
        assert incl_search["total"] == 1
        assert incl_search["snippets"][0]["archived"] is True

        # New edit_plan referencing archived snippet is rejected with LIBRARY_ITEM_ARCHIVED
        err = reels_routes._plan_archived_snippets_error({"snippets": [{"snippetId": "demo-probe"}]})
        assert err is not None
        assert err["reason_code"] == "LIBRARY_ITEM_ARCHIVED"
        assert err["archived"][0]["id"] == "demo-probe"

        # Existing plan support check still recognizes it for rendering
        assert snippet_catalog.has_snippet("demo-probe") is True
        assert snippet_catalog.find_unsupported_snippets([{"snippetId": "demo-probe"}]) == []

        # Restore returns file byte-identical
        rres = asyncio.run(reels_mcp._dispatch_mcp_tool(
            "restore_library_item",
            {"kind": "custom_snippet", "id": "demo-probe"},
        ))
        assert rres["archived"] is False
        assert rres["was_archived"] is True
        after_raw = open(snippets_path, "r", encoding="utf-8").read()
        assert after_raw == before_raw

        assert reels_routes._plan_archived_snippets_error({"snippets": [{"snippetId": "demo-probe"}]}) is None
    finally:
        snippet_catalog._CUSTOM_SNIPPETS_PATH = orig_s
        tmp.cleanup()


def test_archive_restore_custom_motion_template_and_style():
    tmp, snippets_path, templates_path, overrides_path = _with_temp_library()
    orig_t = ml.CUSTOM_TEMPLATES_PATH
    orig_o = ml.MOTION_STYLE_OVERRIDES_PATH
    try:
        ml.CUSTOM_TEMPLATES_PATH = templates_path
        ml.MOTION_STYLE_OVERRIDES_PATH = overrides_path
        before_raw = open(templates_path, "r", encoding="utf-8").read()

        # Archive custom motion template
        t_arch = asyncio.run(reels_mcp._dispatch_mcp_tool(
            "archive_library_item",
            {"kind": "custom_motion_template", "id": "tpl-archive", "reason": "cleanup"},
        ))
        assert t_arch["archived"] is True

        # Archive built-in motion style
        s_arch = asyncio.run(reels_mcp._dispatch_mcp_tool(
            "archive_library_item",
            {"kind": "motion_style", "id": "glass-ui", "reason": "cleanup"},
        ))
        assert s_arch["archived"] is True

        # Default lists exclude both
        tpls_def = asyncio.run(reels_mcp._dispatch_mcp_tool("list_custom_motion_templates", {}))
        assert [t["id"] for t in tpls_def["templates"]] == ["tpl-keep"]

        styles_def = asyncio.run(reels_mcp._dispatch_mcp_tool("list_motion_styles", {}))
        assert "glass-ui" not in {s["id"] for s in styles_def["styles"]}
        assert "tpl-archive" not in {t["id"] for t in styles_def["custom_templates"]}

        # include_archived=true returns both flagged
        styles_all = asyncio.run(reels_mcp._dispatch_mcp_tool("list_motion_styles", {"include_archived": True}))
        s_map = {s["id"]: s for s in styles_all["styles"]}
        assert s_map["glass-ui"]["archived"] is True
        assert s_map["glass-ui"]["archive_reason"] == "cleanup"
        t_map = {t["id"]: t for t in styles_all["custom_templates"]}
        assert t_map["tpl-archive"]["archived"] is True

        # Built-in source dict is untouched
        assert "archived" not in ml.MOTION_STYLES["glass-ui"]

        # New plan referencing archived style/template fails with LIBRARY_ITEM_ARCHIVED
        try:
            ml.validate_and_normalize_plan(
                {"style": "glass-ui", "beats": [{"text": "hello"}]},
                reject_archived=True,
            )
            raise AssertionError("Expected ValueError for archived motion_style")
        except ValueError as exc:
            assert "LIBRARY_ITEM_ARCHIVED" in str(exc)

        try:
            ml.validate_and_normalize_plan(
                {"style": "custom", "beats": [{"text": "hello", "template": "tpl-archive"}]},
                reject_archived=True,
            )
            raise AssertionError("Expected ValueError for archived custom_motion_template")
        except ValueError as exc:
            assert "LIBRARY_ITEM_ARCHIVED" in str(exc)

        # Existing saved plan validation (reject_archived=False) still succeeds
        norm_style = ml.validate_and_normalize_plan({"style": "glass-ui", "beats": [{"text": "hello"}]})
        assert norm_style["style"] == "glass-ui"
        norm_tpl = ml.validate_and_normalize_plan(
            {"style": "custom", "beats": [{"text": "hello", "template": "tpl-archive"}]}
        )
        assert norm_tpl["beats"][0]["template"] == "tpl-archive"

        # Restore custom motion template -> byte-identical file
        asyncio.run(reels_mcp._dispatch_mcp_tool(
            "restore_library_item",
            {"kind": "custom_motion_template", "id": "tpl-archive"},
        ))
        assert open(templates_path, "r", encoding="utf-8").read() == before_raw

        # Restore built-in style -> removed from overrides and back in default list
        asyncio.run(reels_mcp._dispatch_mcp_tool(
            "restore_library_item",
            {"kind": "motion_style", "id": "glass-ui"},
        ))
        styles_after = asyncio.run(reels_media_routes.api_list_motion_styles())
        assert "glass-ui" in {s["id"] for s in styles_after["styles"]}
    finally:
        ml.CUSTOM_TEMPLATES_PATH = orig_t
        ml.MOTION_STYLE_OVERRIDES_PATH = orig_o
        tmp.cleanup()


if __name__ == "__main__":
    test_archive_restore_custom_snippet_byte_identical()
    test_archive_restore_custom_motion_template_and_style()
    print("ALL LIBRARY ARCHIVE TESTS PASSED")
