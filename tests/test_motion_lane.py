"""Tests for full-reel motion_lane engine, 4 styles, ASR alignment, audio mix, and MCP/HTTP routes."""

import asyncio
import json
import os
import shutil
import subprocess

import motion_lane_renderer as ml
import reels_mcp
import reels_media_routes
import reels_routes


def test_list_styles_and_validation():
    res = ml.list_motion_styles(include_archived=True)
    ids = {s["id"] for s in res["styles"]}
    assert ids == {"evidence-board", "glass-ui", "neon-glow", "editorial-cutout"}

    # HTTP + MCP
    assert asyncio.run(reels_media_routes.api_list_motion_styles())["version"] == 1
    mcp_res = asyncio.run(reels_mcp._dispatch_mcp_tool("list_motion_styles", {"include_archived": True}))
    assert len(mcp_res["styles"]) == 4

    # Arabic auto-RTL normalization
    norm = ml.validate_and_normalize_plan({
        "style": "editorial-cutout",
        "lang": "ar",
        "beats": [
            {"text": "لكن نموك متوقف", "accent_word": "نموك", "template": "halftone-hook", "tone": "dark"},
            {"text": "المحتوى مجرد ضوضاء", "accent_word": "ضوضاء", "template": "curve-band", "tone": "light"},
        ],
    })
    assert norm["dir"] == "rtl"
    assert norm["duration_sec"] > 2.0

    # Reject unknown style
    try:
        ml.validate_and_normalize_plan({"style": "unknown-style", "beats": [{"text": "Hi"}]})
        raise AssertionError("Expected ValueError for unknown style")
    except ValueError:
        pass


def test_asr_alignment_visual_leads_voice():
    plan = {
        "style": "evidence-board",
        "lang": "en",
        "beats": [
            {"text": "File 01", "anchor": "mysterious", "template": "polaroid"},
            {"text": "The Suspect", "anchor": "suspect", "template": "report"},
        ],
    }
    words = [
        {"word": "A", "start": 0.1, "end": 0.2},
        {"word": "mysterious", "start": 0.40, "end": 0.90},
        {"word": "clue", "start": 0.95, "end": 1.30},
        {"word": "pointed", "start": 1.40, "end": 1.80},
        {"word": "to", "start": 1.85, "end": 1.95},
        {"word": "the", "start": 2.00, "end": 2.10},
        {"word": "suspect", "start": 2.60, "end": 3.20},
    ]
    aligned = ml.align_plan_to_asr(plan, words)
    assert aligned["meta"]["asr_aligned"] is True
    assert abs(aligned["beats"][1]["start_sec"] - (2.60 - 0.15)) < 0.01
    assert aligned["beats"][0]["end_sec"] == aligned["beats"][1]["start_sec"]


def test_auto_sfx_mapping_for_all_styles():
    for style, tpl, tone in (
        ("evidence-board", "polaroid", None),
        ("glass-ui", "app-card", "blue"),
        ("neon-glow", "break-card", "red"),
        ("editorial-cutout", "taped-cutout", "light"),
    ):
        plan = {
            "style": style,
            "lang": "en",
            "auto_sfx": True,
            "beats": [
                {"start_sec": 0.0, "end_sec": 2.0, "template": tpl, "text": "Beat 1", "tone": "dark" if style == "editorial-cutout" else "green"},
                {"start_sec": 2.0, "end_sec": 4.0, "template": tpl, "text": "Beat 2", "tone": tone},
            ],
        }
        evs = ml.build_motion_sfx_events(plan)
        assert len(evs) >= 2
        assert all(os.path.isfile(e["path"]) for e in evs)


def test_auto_sfx_defaults_to_false_and_preserves_explicit_sfx():
    base_plan = {
        "style": "evidence-board",
        "lang": "en",
        "beats": [
            {"start_sec": 0.0, "end_sec": 2.0, "template": "polaroid", "text": "Beat 1", "tone": "green"},
            {"start_sec": 2.0, "end_sec": 4.0, "template": "polaroid", "text": "Beat 2"},
        ],
    }
    assert ml.build_motion_sfx_events(base_plan) == []

    explicit_plan = {**base_plan, "sfx": [{"asset": "pop", "at_sec": 1.0}]}
    evs = ml.build_motion_sfx_events(explicit_plan)
    assert len(evs) == 1
    assert evs[0]["asset"] == "pop"


def test_render_stills_all_4_styles(tmp_path):
    samples = [
        (
            "evidence-board",
            "ar",
            [
                {"start_sec": 0, "end_sec": 2.5, "template": "polaroid", "text": "ملف القضية رقم ١", "subtitle": "١٩٨٦", "props": {"circle": True}},
                {"start_sec": 2.5, "end_sec": 5.0, "template": "lineup", "text": "المشتبه بهم", "props": {"names": ["شاهد أ", "شاهد ب", "شاهد ج"]}},
            ],
        ),
        (
            "glass-ui",
            "ar",
            [
                {"start_sec": 0, "end_sec": 2.5, "template": "app-card", "text": "خطوة واحدة أسرع", "accent_word": "أسرع", "props": {"button": "تشغيل"}},
                {"start_sec": 2.5, "end_sec": 5.0, "template": "step-card", "text": "نتائج فورية", "accent_word": "فورية", "tone": "success", "props": {"step": 2, "progress": 88}},
            ],
        ),
        (
            "neon-glow",
            "en",
            [
                {"start_sec": 0, "end_sec": 2.0, "template": "mannequin", "text": "GROWTH WINS", "accent_word": "GROWTH", "tone": "green"},
                {"start_sec": 2.0, "end_sec": 4.0, "template": "graph", "text": "NOISE KILLS", "accent_word": "KILLS", "tone": "red"},
            ],
        ),
        (
            "editorial-cutout",
            "ar",
            [
                {"start_sec": 0, "end_sec": 2.0, "template": "halftone-hook", "text": "لكن نموك متوقف؟", "accent_word": "نموك", "subtitle": "بلا حركة", "tone": "dark"},
                {"start_sec": 2.0, "end_sec": 4.0, "template": "diagonal-frame", "text": "القيمة الحقيقية", "accent_word": "الحقيقية", "tone": "light", "props": {"number": "1", "kind": "bills", "bottom_kind": "lantern"}},
            ],
        ),
    ]
    for style, lang, beats in samples:
        out_dir = str(tmp_path / style)
        res = ml.render_motion_stills(
            {"style": style, "lang": lang, "beats": beats},
            out_dir,
            scale=0.35,
        )
        assert len(res["stills"]) == 2
        assert res["contact_sheet"] and os.path.isfile(res["contact_sheet"])
        assert os.path.getsize(res["contact_sheet"]) > 5000


def test_render_short_video_with_audio_and_mcp_flow(tmp_path):
    slug = "_test_motion_lane_tmp"
    rdir = reels_routes._reel_dir(slug)
    try:
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "Motion Test", "status": "draft"}, f)

        # Synthetic 2s VO WAV
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        vo_wav = os.path.join(rdir, "vo.wav")
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0", "-ar", "48000", "-ac", "2", vo_wav],
            check=True, capture_output=True,
        )

        # Save motion plan via MCP
        plan = {
            "style": "editorial-cutout",
            "lang": "ar",
            "fps": 30,
            "beats": [
                {"start_sec": 0.0, "end_sec": 1.0, "template": "halftone-hook", "text": "لكن نموك متوقف", "accent_word": "نموك", "tone": "dark"},
                {"start_sec": 1.0, "end_sec": 2.0, "template": "taped-cutout", "text": "محتواك يستحق", "accent_word": "يستحق", "tone": "light", "props": {"kind": "keyboard"}},
            ],
        }
        saved = asyncio.run(reels_mcp._dispatch_mcp_tool("save_motion_plan", {"reel_id": slug, "plan": plan}))
        assert saved["status"] == "ok"
        assert saved["motion_style"] == "editorial-cutout"

        # Preview stills via MCP
        prev = asyncio.run(reels_mcp._dispatch_mcp_tool("preview_motion_stills", {"reel_id": slug, "scale": 0.35}))
        assert prev["status"] == "ok"
        assert prev["contact_sheet_url"]

        # Mix audio + render short 2s MP4
        mix_wav = os.path.join(rdir, "motion_mix.wav")
        mixed = ml.mix_motion_audio(rdir, saved["plan"], {"title": "Motion Test"}, mix_wav)
        assert mixed and os.path.isfile(mixed)

        out_mp4 = os.path.join(rdir, "final.mp4")
        v_res = ml.render_motion_video(saved["plan"], out_mp4, audio_path=mixed, scale=0.5, reel_dir=rdir)
        assert v_res["rendered"] is True
        assert v_res["size_bytes"] > 10000
        assert v_res["qa"]["passed"] is True
        audio_chk = [c for c in v_res["qa"]["checks"] if c["check"] == "audio_stream"][0]
        assert audio_chk["ok"] is True
    finally:
        shutil.rmtree(rdir, ignore_errors=True)


def test_custom_motion_template_register_preview_render_delete(tmp_path):
    tid = "test-pastel-card"
    try:
        reg = asyncio.run(reels_mcp._dispatch_mcp_tool("register_custom_motion_template", {
            "id": tid,
            "name": "Warm Pastel Card",
            "description": "Pinterest Pin 1 warm pastel gradient card with dashed leader",
            "tags": ["pastel", "editorial"],
            "lang": "ar",
            "css": ".tp-wrap{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;background:linear-gradient(160deg,#fbb78f,#fff4ee);font-family:'Cairo',sans-serif;}.tp-h{font-size:72px;font-weight:800;color:#2b231e;}.tp-acc{color:#d95d24;}",
            "render_js": "const p=ML.easeOutExpo(ML.clamp(localT/0.4)); stage.innerHTML=`<div class='tp-wrap'><div class='tp-h' style='opacity:${p.toFixed(2)}'>${ML.formatHeadline(beat.text, beat.accent_word, 'tp-acc')}</div></div>`;",
            "sample_beat": {"text": "قالب باستيل دافئ", "accent_word": "باستيل"},
        }))
        assert reg["status"] == "ok"
        assert reg["preview_url"] == f"/reels/templates-assets/motion_{tid}.png"
        prev_file = os.path.join(ml.TEMPLATE_PREVIEWS_DIR, f"motion_{tid}.png")
        assert os.path.isfile(prev_file) and os.path.getsize(prev_file) > 3000

        # Listed in both HTTP and MCP
        listed = asyncio.run(reels_media_routes.api_list_custom_motion_templates())
        assert any(x["id"] == tid for x in listed["templates"])
        mcp_listed = asyncio.run(reels_mcp._dispatch_mcp_tool("list_custom_motion_templates", {}))
        assert any(x["id"] == tid for x in mcp_listed["templates"])

        # Usable in a style='custom' motion_plan render
        stills = ml.render_motion_stills(
            {
                "style": "custom",
                "lang": "ar",
                "beats": [{"start_sec": 0, "end_sec": 2.0, "template": tid, "text": "تصميم مخصص", "accent_word": "مخصص"}],
            },
            str(tmp_path / "custom_out"),
            scale=0.35,
        )
        assert len(stills["stills"]) == 1
        assert os.path.isfile(stills["stills"][0]["path"])

        # Delete via MCP
        del_res = asyncio.run(reels_mcp._dispatch_mcp_tool("delete_custom_motion_template", {"template_id": tid}))
        assert del_res["deleted"] == tid
        assert not os.path.isfile(prev_file)
    finally:
        ml.delete_custom_motion_template(tid)
