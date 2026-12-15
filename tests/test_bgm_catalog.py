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
