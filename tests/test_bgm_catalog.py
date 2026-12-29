"""Tests for BGM library catalog, autoscan merge preservation, and write validation."""

import asyncio

import bgm_catalog
import reels_routes


def test_public_catalog_shape_and_autoscan():
    cat = bgm_catalog.public_catalog()
    assert cat["version"] == 2
    assert "how_measured" in cat
    assert "rules" in cat and len(cat["rules"]) >= 5
    by_name = {t["filename"]: t for t in cat["tracks"]}

    choir = by_name["Drifting-Choir-Heartbeat.mp3"]
    assert choir["kind"] == "bed"
    assert choir["duration_s"] == 178.4
    assert choir["onsets_per_sec"] == 2.79

    # Newly discovered file on disk should be auto-measured with Pixabay attribution
    riser = by_name["audiopapkin-riser-hit-sfx-001-289802.mp3"]
    assert riser["kind"] == "sting"
    assert riser["duration_s"] > 0
    assert riser["licence"] == "Pixabay Content License"
    assert "audiopapkin" in (riser["attribution"] or "")


def test_bgm_track_validation():
    assert bgm_catalog.validate_bgm_track("") == ""
    assert bgm_catalog.validate_bgm_track(None) == ""
    assert bgm_catalog.validate_bgm_track("Drifting-Choir-Heartbeat.mp3") == "Drifting-Choir-Heartbeat.mp3"

    for bad in (
        ["Drifting-Choir-Heartbeat.mp3"],
        "NonExistent-Track.mp3",
        "audioknap-destruction-647169.mp3",  # sting
    ):
        try:
            bgm_catalog.validate_bgm_track(bad)
            raise AssertionError(f"Expected ValueError for {bad!r}")
        except ValueError:
            pass


def test_merge_preserves_human_fields():
    fname = "Drifting-Choir-Heartbeat.mp3"
    orig = bgm_catalog.get_track(fname)
    try:
        bgm_catalog.update_track_metadata(fname, {"mood": "solemn-mystery", "notes": "great for tomb intros"})
        bgm_catalog.sync_catalog(force=True)
        after = bgm_catalog.get_track(fname)
        assert after["mood"] == "solemn-mystery"
        assert after["notes"] == "great for tomb intros"
    finally:
        bgm_catalog.update_track_metadata(fname, {"mood": orig.get("mood"), "notes": orig.get("notes")})


def test_api_list_bgm_endpoint():
    res = asyncio.run(reels_routes.api_list_bgm())
    assert res["version"] == 2
    assert len(res["tracks"]) >= 22
    assert "how_measured" in res


def test_bgm_segments_validation_and_mix(tmp_path):
    # Valid multi-segment: bed + sting
    segs = bgm_catalog.validate_bgm_segments([
        {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 0, "end_sec": 3.0, "volume": 0.2},
        {"track": "audiopapkin-riser-hit-sfx-001-289802.mp3", "start_sec": 1.5, "end_sec": 4.0, "fade_in_sec": 0.1, "fade_out_sec": 0.2, "volume_db": -12},
    ])
    assert len(segs) == 2
    assert segs[1]["kind"] == "sting"

    # Overlapping beds allowed for crossfades / layering
    ov_beds = bgm_catalog.validate_bgm_segments([
        {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 0.0, "end_sec": 3.5, "fade_out_sec": 0.5},
        {"track": "Drifting-Choir-Heartbeat.mp3", "start_sec": 3.0, "end_sec": 6.0, "fade_in_sec": 0.5},
    ])
    assert len(ov_beds) == 2

    # Reject sting stretched past its duration
    try:
        bgm_catalog.validate_bgm_segments([
            {"track": "audiopapkin-riser-hit-sfx-001-289802.mp3", "start_sec": 0, "end_sec": 20.0},
        ])
        raise AssertionError("Expected ValueError for sting longer than duration")
    except ValueError:
        pass

    # End-to-end FFmpeg mix via _sync_vo_to_viedit on a temporary reel
    import os, shutil, subprocess, json
    slug = "_test_bgm_segs_tmp"
    rdir = reels_routes._reel_dir(slug)
    pdir = os.path.join(reels_routes.VIEDIT_PROJECTS_DIR, slug)
    try:
        os.makedirs(rdir, exist_ok=True)
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        vo_wav = os.path.join(rdir, "vo.wav")
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4.5", "-ar", "48000", "-ac", "2", vo_wav],
            check=True, capture_output=True,
        )
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"title": "Test", "bgm_segments": segs}, f)
        res = reels_routes._sync_vo_to_viedit(slug)
        assert res["synced"] is True
        assert res["bgm_segments_count"] == 2
        assert os.path.isfile(res["vo_bgm_wav"]) and os.path.getsize(res["vo_bgm_wav"]) > 10000
    finally:
        shutil.rmtree(rdir, ignore_errors=True)
        shutil.rmtree(pdir, ignore_errors=True)


def test_sting_timing_and_bed_energy_windows():
    cat = bgm_catalog.public_catalog()
    by_name = {t["filename"]: t for t in cat["tracks"]}

    choir = by_name["Drifting-Choir-Heartbeat.mp3"]
    assert choir["peak_window"]["start_sec"] == 130
    assert choir["peak_window"]["end_sec"] == 150
    assert choir["quiet_window"]["level_dbfs"] < choir["peak_window"]["level_dbfs"]

    sweep = by_name["alex_kizenkov-panned-sweep-punchy-hit-642184.mp3"]
    assert 1.5 <= sweep["t_hit"] <= 2.5
    assert 0.0 <= sweep["audible_start"] < sweep["t_hit"] < sweep["audible_end"] <= sweep["duration_s"]
    assert 0.18 <= sweep["suggested_volume"] <= 0.75


def test_place_sting_math_and_validation():
    # Normal reveal: full build, offset = 0
    res = bgm_catalog.place_sting("panned-sweep", reveal_sec=30.0)
    seg = res["segment"]
    assert seg["track"] == "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3"
    assert seg["offset_sec"] == 0.0
    assert abs((seg["start_sec"] + res["t_hit"]) - 30.0) <= 0.02
    assert seg["end_sec"] > 30.0
    # Must pass bgm_segments validator cleanly
    validated = bgm_catalog.validate_bgm_segments([seg])
    assert len(validated) == 1

    # Early reveal: build trimmed via offset_sec, starts at 0.0
    early = bgm_catalog.place_sting("panned-sweep", reveal_sec=1.0)
    eseg = early["segment"]
    assert eseg["start_sec"] == 0.0
    assert eseg["offset_sec"] == round(early["t_hit"] - 1.0, 2)
    assert bgm_catalog.validate_bgm_segments([eseg])

    # max_build_sec and tail_sec and volume overrides
    trimmed = bgm_catalog.place_sting(
        "riser-wildfire", reveal_sec=20.0, max_build_sec=3.0, tail_sec=2.0, volume=0.42
    )
    tseg = trimmed["segment"]
    assert tseg["start_sec"] == 17.0
    assert tseg["offset_sec"] == round(trimmed["t_hit"] - 3.0, 2)
    assert tseg["end_sec"] == 22.0
    assert tseg["volume"] == 0.42
    assert bgm_catalog.validate_bgm_segments([tseg])

    # Reject bed track
    try:
        bgm_catalog.place_sting("Drifting-Choir-Heartbeat.mp3", reveal_sec=10.0)
        raise AssertionError("Expected ValueError for bed track")
    except ValueError:
        pass


def test_place_sting_cli():
    import json, os, subprocess, sys
    script = os.path.join(bgm_catalog.BASE_DIR, "place_sting.py")
    p_list = subprocess.run([sys.executable, script, "--list"], capture_output=True, text=True, check=True)
    assert "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3" in p_list.stdout

    p_one = subprocess.run(
        [sys.executable, script, "panned-sweep", "--reveal", "30", "--json"],
        capture_output=True, text=True, check=True,
    )
    seg = json.loads(p_one.stdout)
    assert seg["track"] == "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3"
    assert seg["offset_sec"] == 0.0


def test_sfx_catalog_and_routes_and_mcp():
    import reels_media_routes
    import reels_mcp

    sfx = asyncio.run(reels_media_routes.api_list_sfx())
    assert sfx["count"] >= 8
    by_id = {x["id"]: x for x in sfx["sfx"]}
    assert "swoosh-soft" in by_id
    assert by_id["swoosh-soft"]["url"] == "/reels/sfx/swoosh-soft.wav"
    assert by_id["swoosh-soft"]["duration_s"] > 0
    assert by_id["swoosh-soft"]["t_hit"] >= 0

    # Serve by filename and by bare id
    resp_wav = asyncio.run(reels_media_routes.api_serve_sfx("swoosh-soft.wav"))
    assert resp_wav.status_code == 200
    resp_id = asyncio.run(reels_media_routes.api_serve_sfx("swoosh-soft"))
    assert resp_id.status_code == 200
    resp_404 = asyncio.run(reels_media_routes.api_serve_sfx("does-not-exist"))
    assert resp_404.status_code == 404

    # HTTP GET place-sting
    http_placed = asyncio.run(reels_media_routes.api_place_sting_get(sting="panned-sweep", reveal_sec=30.0))
    assert http_placed["segment"]["track"] == "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3"

    # MCP tools
    mcp_sfx = asyncio.run(reels_mcp._dispatch_mcp_tool("list_sfx", {}))
    assert mcp_sfx["count"] == sfx["count"]
    mcp_placed = asyncio.run(reels_mcp._dispatch_mcp_tool("place_sting", {"sting": "panned-sweep", "reveal_sec": 30.0}))
    assert mcp_placed["segment"]["track"] == "alex_kizenkov-panned-sweep-punchy-hit-642184.mp3"
