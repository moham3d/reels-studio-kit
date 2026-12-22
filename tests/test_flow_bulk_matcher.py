"""Tests for standalone flow_bulk_matcher module (unwired from routes/MCP)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import flow_bulk_matcher as fbm
import flow_json_prompt as fjp

STYLE = {
    "medium": (
        "hand-cut documentary paper collage on aged newsprint and archival map surfaces, "
        "black and white halftone photograph cutouts with rough scissor-cut edges and offset accent strokes"
    ),
    "palette": "desaturated archival palette of tan, ink black, and halftone gray with ONE hot red signal accent",
    "lighting": "matte, flat even documentary lighting with soft cutout drop shadows",
}

NEG = ["digital illustration", "cartoon", "outer border", "watermark"]


def _beat(beat_number: int, timecode: str, subject: str, headline: str | None = None) -> dict:
    elements = [
        {
            "id": "background",
            "box": {"x": 0.5, "y": 0.5, "width": 1.0, "height": 1.0},
            "anchor": "full-bleed edge-to-edge canvas",
            "description": "full-bleed aged newsprint and archival map surface",
        },
        {
            "id": "subject",
            "box": {"x": 0.5, "y": 0.48, "width": 0.86, "height": 0.54},
            "anchor": "centre of the art band",
            "description": subject,
        },
    ]
    if headline:
        elements.append({
            "id": "top_headline",
            "box": {"x": 0.5, "y": 0.055, "width": 0.84, "height": 0.068},
            "anchor": "centred in the title band",
            "text": headline,
            "styling": "large bold condensed Arabic headline in ink black",
        })
    return {
        "beat_number": beat_number,
        "timecode": timecode,
        "task": "image_generation",
        "aspect_ratio": "9:16",
        "coordinate_system": {
            "origin": "top_left",
            "range": "0.0_to_1.0",
            "box_format": "center_x, center_y, width, height",
        },
        "style": STYLE,
        "elements": elements,
        "negative_prompt": list(NEG),
    }


SAMPLE_3 = [
    _beat(
        1,
        "0.0s",
        "A single torn calendar page showing September 2021 pinned over a vintage archival map fragment of eastern Yemen and Al-Mahra desert.",
        headline="سبتمبر 2021",
    ),
    _beat(
        3,
        "4.8s",
        "Top-down halftone black and white aerial photograph cutout of a stark circular sinkhole opening in flat barren desert rock, red marker circle around the rim.",
    ),
    _beat(
        6,
        "12.8s",
        "Halftone top-down cutout of the circular Well of Barhout opening with a hand-drawn red architectural measurement line spanning across its diameter.",
        headline="30 مترا",
    ),
]


def test_prepare_bulk_prompts_orders_unique_lead_first_and_stays_valid_flow_json():
    bundle = fbm.prepare_bulk_prompts(SAMPLE_3)
    assert bundle["total"] == 3
    assert bundle["batch_count"] == 1
    assert bundle["invalid"] == []

    for p in bundle["prompts"]:
        keys = list(p.keys())
        assert keys[:3] == ["scene_id", "filename_hint", "subject_anchor"]
        assert keys[-1] == "negative_prompt"
        assert "scene id or filename hint rendered in image" in p["negative_prompt"]
        # elements[] remain back-to-front per flow_json_prompt Rule 7
        assert p["elements"][0]["id"] == "background"
        assert fjp.validate_flow_json_prompt(p)["valid"] is True

    # Filler verb "showing" must not leak into Beat 1's slug
    b01_hint = bundle["manifest"][0]["filename_hint"]
    assert "showing" not in b01_hint
    assert b01_hint.startswith("B01_")
    assert "calendar" in b01_hint


def test_prepare_bulk_prompts_chunks_27_beats_into_24_plus_3():
    deck_27 = [_beat(i, f"{i}.0s", f"Unique subject item{i} artifact on table.") for i in range(1, 28)]
    bundle = fbm.prepare_bulk_prompts(deck_27, batch_size=24)
    assert bundle["total"] == 27
    assert bundle["batch_count"] == 2
    assert len(bundle["batches"][0]) == 24
    assert len(bundle["batches"][1]) == 3


def test_match_tier1_exact_id_out_of_order():
    manifest = fbm.prepare_bulk_prompts(SAMPLE_3)["manifest"]
    files = [
        "B06_well_barhout_architectural_measurement_8f2a.jpg",
        "B01_calendar_september_2021_yemen_1c9d.jpg",
        "B03_aerial_sinkhole_barren_desert_7e4b.jpg",
    ]
    report = fbm.match_bulk_downloads(files, manifest)
    assert report["matched"] == 3
    assert report["flagged"] == 0
    mapping = {r["file"]: (r["scene_id"], r["tier"]) for r in report["results"]}
    assert mapping["B06_well_barhout_architectural_measurement_8f2a.jpg"] == ("B06", "T1_EXACT_ID")
    assert mapping["B01_calendar_september_2021_yemen_1c9d.jpg"] == ("B01", "T1_EXACT_ID")
    assert mapping["B03_aerial_sinkhole_barren_desert_7e4b.jpg"] == ("B03", "T1_EXACT_ID")


def test_match_tier2_dropped_ids_mid_prompt_keywords():
    manifest = fbm.prepare_bulk_prompts(SAMPLE_3)["manifest"]
    files = [
        "circular_sinkhole_barren_desert_rim_0912.jpg",
        "architectural_measurement_diameter_well_barhout_3319.jpg",
        "torn_calendar_september_2021_yemen_map_5541.jpg",
    ]
    report = fbm.match_bulk_downloads(files, manifest)
    assert report["matched"] == 3
    assert report["flagged"] == 0
    mapping = {r["file"]: (r["scene_id"], r["tier"]) for r in report["results"]}
    assert mapping["circular_sinkhole_barren_desert_rim_0912.jpg"] == ("B03", "T2_UNIQUE_KW")
    assert mapping["architectural_measurement_diameter_well_barhout_3319.jpg"] == ("B06", "T2_UNIQUE_KW")
    assert mapping["torn_calendar_september_2021_yemen_map_5541.jpg"] == ("B01", "T2_UNIQUE_KW")


def test_match_worst_case_boilerplate_resolves_via_elimination():
    manifest = fbm.prepare_bulk_prompts(SAMPLE_3)["manifest"]
    files = [
        "hand_cut_paper_collage_newsprint_calendar_x91.jpg",
        "hand_cut_paper_collage_circular_opening_x44.jpg",
        "hand_cut_paper_collage_newsprint_sinkhole_x72.jpg",
    ]
    report = fbm.match_bulk_downloads(files, manifest)
    assert report["matched"] == 3
    assert report["flagged"] == 0
    mapping = {r["file"]: (r["scene_id"], r["tier"], r["confidence"]) for r in report["results"]}
    assert mapping["hand_cut_paper_collage_newsprint_calendar_x91.jpg"] == ("B01", "T2_UNIQUE_KW", "high")
    assert mapping["hand_cut_paper_collage_newsprint_sinkhole_x72.jpg"] == ("B03", "T2_UNIQUE_KW", "high")
    # Ambiguous tie between B03 & B06 resolves cleanly to the sole unclaimed beat B06
    assert mapping["hand_cut_paper_collage_circular_opening_x44.jpg"] == ("B06", "T2_ELIMINATED", "medium")


def test_match_flags_completely_unidentifiable_filename():
    manifest = fbm.prepare_bulk_prompts(SAMPLE_3)["manifest"]
    files = [
        "hand_cut_paper_collage_newsprint_x01.jpg",
        "hand_cut_paper_collage_halftone_x02.jpg",
    ]
    report = fbm.match_bulk_downloads(files, manifest)
    assert report["matched"] == 0
    assert report["flagged"] == 2
    assert all(r["tier"] == "T3_AMBIGUOUS" for r in report["results"])


def test_apply_matches_copies_safely_in_tmp_dir(tmp_path: Path):
    downloads = tmp_path / "downloads"
    sorted_dir = tmp_path / "sorted"
    downloads.mkdir()
    for name in (
        "B06_well_barhout_measurement.jpeg",
        "torn_calendar_september_yemen.jpg",
        "circular_sinkhole_barren_rim.jpg",
    ):
        (downloads / name).write_bytes(b"fake-img")

    manifest = fbm.prepare_bulk_prompts(SAMPLE_3)["manifest"]
    files = sorted(p.name for p in downloads.iterdir())
    report = fbm.match_bulk_downloads(files, manifest)

    dry = fbm.apply_matches(report, downloads, sorted_dir, dry_run=True)
    assert all(a["status"] == "dry_run" for a in dry)
    assert not sorted_dir.exists()

    done = fbm.apply_matches(report, downloads, sorted_dir, dry_run=False)
    assert all(a["status"] == "copied" for a in done)
    assert sorted(p.name for p in sorted_dir.iterdir()) == [
        "scene01.jpg",
        "scene02.jpg",
        "scene03.jpeg",
    ]
    assert json.loads(json.dumps(report))["matched"] == 3


def test_match_real_flow_ellipsis_truncated_filenames():
    manifest = fbm.prepare_bulk_prompts(SAMPLE_3)["manifest"]
    files = [
        "Aerial_photograph_of_desert_sink…_91a9a6e7.jpg",
        "Calendar_page_on_map_e2f80b61.jpg",
        "Architectural_measurement_of_cir…_5f589001.jpg",
    ]
    report = fbm.match_bulk_downloads(files, manifest)
    assert report["matched"] == 3
    assert report["flagged"] == 0
    by_file = {r["file"]: r for r in report["results"]}
    assert by_file["Aerial_photograph_of_desert_sink…_91a9a6e7.jpg"]["scene_id"] == "B03"
    assert "sink->sinkhole" in by_file["Aerial_photograph_of_desert_sink…_91a9a6e7.jpg"]["hits"]
    assert by_file["Calendar_page_on_map_e2f80b61.jpg"]["scene_id"] == "B01"
    assert by_file["Architectural_measurement_of_cir…_5f589001.jpg"]["scene_id"] == "B06"


def test_extract_scene_meta_from_flow_dom_alt():
    alt = '{\n    "scene_id": "B06",\n    "filename_hint": "B06_well_barhout_architectural_measurement",\n    "sub'
    sid, hint = fbm.extract_scene_meta_from_alt(alt)
    assert sid == "B06"
    assert hint == "B06_well_barhout_architectural_measurement"


def test_generate_flow_scenes_uses_bulk_and_falls_back_for_missing(tmp_path: Path):
    import asyncio
    import flow_media

    bulk_calls = []
    single_calls = []
    orig_bulk = flow_media.generate_flow_images_bulk
    orig_single = flow_media.generate_flow_image

    async def fake_bulk(image_jobs, aspect_ratio="9:16", **kwargs):
        bulk_calls.append([j["scene_id"] for j in image_jobs])
        # Intentionally return only B01 & B03 so B06 triggers single-image fallback.
        saved = {}
        for j in image_jobs:
            if j["scene_id"] in ("B01", "B03"):
                Path(j["out_path"]).write_bytes(b"bulk-img")
                saved[j["scene_id"].upper()] = {
                    "out_path": j["out_path"],
                    "size_bytes": 8,
                    "filename_hint": f"{j['scene_id']}_hint",
                    "match_tier": "T0_DOM_ALT",
                    "flow_filename": f"flow_{j['scene_id']}.jpg",
                }
        return saved

    async def fake_single(prompt, out_path, aspect_ratio="9:16", **kwargs):
        single_calls.append(Path(out_path).name)
        Path(out_path).write_bytes(b"fallback-img")
        return out_path

    flow_media.generate_flow_images_bulk = fake_bulk
    flow_media.generate_flow_image = fake_single
    try:
        scenes = [
            {"scene_id": "B01", "prompt": SAMPLE_3[0], "media_type": "image"},
            {"scene_id": "B03", "prompt": SAMPLE_3[1], "media_type": "image"},
            {"scene_id": "B06", "prompt": SAMPLE_3[2], "media_type": "image"},
        ]
        res = asyncio.run(flow_media.generate_flow_scenes(str(tmp_path), scenes, media_type="image"))
    finally:
        flow_media.generate_flow_images_bulk = orig_bulk
        flow_media.generate_flow_image = orig_single

    assert bulk_calls == [["B01", "B03", "B06"]]
    assert single_calls == ["B06.jpg"]
    assert [r["scene_id"] for r in res] == ["B01", "B03", "B06"]
    assert res[0]["match_tier"] == "T0_DOM_ALT"
    assert res[1]["match_tier"] == "T0_DOM_ALT"
    assert res[2]["match_tier"] == "FALLBACK_SINGLE"
