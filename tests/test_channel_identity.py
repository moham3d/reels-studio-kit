"""Tests for per-channel identity document storage, validation, REST routes, scoped auth,
cache headers, render warning, and schedule advisory warning (ci_0b3467e05fb4 / ci_0c3ab07db27a).
"""

from __future__ import annotations

import copy
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import channels
import reels_routes
import server


def _sample_identity(channel_id: str = "unsealedtombs", language: str = "en", publishing: str = "manual") -> dict:
    return {
        "channel_id": channel_id,
        "version": 99,
        "updated_at": "1999-01-01T00:00:00Z",
        "palette": {
            "paper": "#E7DCC6",
            "ink": "#1B1714",
            "accent": "#2E5F53",
            "highlight": "#FACC15",
            "kraft": "#C4AE8C",
            "brass": "#B08A42",
        },
        "typography": {
            "headline": {"family": "serif, generated inside the image", "size_px": None},
            "subhead": {"family": "serif, generated inside the image", "size_px": None},
            "caption": {"family": "lalezar", "size_px": 60},
        },
        "layer_order": [
            "generated_collage_background",
            "foreground_photo_torn_paper",
            "green_thread",
            "captions",
            "source_card",
        ],
        "caption": {
            "size_px": 60,
            "highlight_color": "#FACC15",
            "position": "bottom",
            "highlight_rule": "one word in yellow",
            "preset": "word-pill",
            "text_color": "#FFFFFF",
        },
        "thread": {
            "color": "#2E5F53",
            "from": "brass pin head",
            "to": "brass end dot",
            "angle_deg": 20,
            "angle_reference": "degrees from vertical, leaning left as it descends",
            "width_px": 6,
        },
        "background_prompt": "Vintage scrapbook with {headline} and {subhead}.",
        "voice": {"name": "Charon", "pace_wps": 2.19},
        "language": language,
        "cadence": {"days": ["Mon", "Wed", "Fri"], "time": "16:00", "timezone": "Africa/Cairo"},
        "publishing": publishing,
        "publishing_note": "requires per-reel approval",
    }


@pytest.fixture()
def isolated_channels(tmp_path, monkeypatch):
    import api_keys

    ch_path = str(tmp_path / "channels.json")
    keys_path = str(tmp_path / "api_keys.json")
    id_dir = str(tmp_path / "channel_identities")
    ps_path = str(tmp_path / "prompt_settings.json")
    creds_dir = str(tmp_path / "creds")
    monkeypatch.setattr(channels, "CHANNELS_PATH", ch_path)
    monkeypatch.setattr(api_keys, "DEFAULT_KEYS_PATH", keys_path)
    monkeypatch.setattr(channels, "CHANNEL_IDENTITIES_DIR", id_dir)
    monkeypatch.setattr(channels, "PROMPT_SETTINGS_PATH", ps_path)
    monkeypatch.setattr(channels, "CHANNELS_CREDS_DIR", creds_dir)
    channels.ensure_channels_initialized()
    channels.create_channel({
        "channel_id": "unsealedtombs",
        "display_name": "Unsealed Tombs",
        "language": "en",
    })
    ut_key = api_keys.issue_key(
        "test-ut", ["unsealedtombs"], ["channels:read", "channels:identity:write"], keys_path=keys_path
    )["api_key"]
    ta_key = api_keys.issue_key(
        "test-ta", ["taaraf"], ["channels:read", "channels:identity:write"], keys_path=keys_path
    )["api_key"]
    client = TestClient(server.app)
    return {
        "client": client,
        "master": {"X-Api-Key": server.API_KEY},
        "ut": {"X-Api-Key": ut_key},
        "ta": {"X-Api-Key": ta_key},
        "id_dir": id_dir,
        "tmp_path": tmp_path,
    }


def test_identity_get_404_when_missing(isolated_channels):
    client = isolated_channels["client"]
    for prefix in ("/reels/api/channels", "/channels"):
        r = client.get(f"{prefix}/unsealedtombs/identity", headers=isolated_channels["ut"])
        assert r.status_code == 404
        assert r.json()["error_code"] == "IDENTITY_NOT_FOUND"


def test_identity_put_get_version_bump_and_cache_headers(isolated_channels):
    client = isolated_channels["client"]
    payload = _sample_identity("wrong-id", language="en", publishing="manual")
    before_ch = channels.get_channel("unsealedtombs")

    # Channel-scoped key may PUT its own identity; client version/updated_at/channel_id ignored.
    r1 = client.put("/reels/api/channels/unsealedtombs/identity", json=payload, headers=isolated_channels["ut"])
    assert r1.status_code == 200, r1.text
    doc1 = r1.json()
    assert doc1["channel_id"] == "unsealedtombs"
    assert doc1["version"] == 1
    assert doc1["updated_at"] != "1999-01-01T00:00:00Z"
    assert doc1["palette"]["kraft"] == "#C4AE8C"
    assert doc1["publishing_note"] == "requires per-reel approval"

    # Existing channel settings in channels.json must remain untouched.
    after_ch = channels.get_channel("unsealedtombs")
    assert after_ch == before_ch

    # Second PUT via bare /channels/<id>/identity alias bumps version to 2.
    payload2 = copy.deepcopy(payload)
    payload2["palette"]["accent"] = "#1F4B43"
    r2 = client.put("/channels/unsealedtombs/identity", json=payload2, headers=isolated_channels["ut"])
    assert r2.status_code == 200
    doc2 = r2.json()
    assert doc2["version"] == 2
    assert doc2["palette"]["accent"] == "#1F4B43"

    # GET is safe & cacheable with ETag / 304 support.
    g1 = client.get("/channels/unsealedtombs/identity", headers=isolated_channels["ut"])
    assert g1.status_code == 200
    assert g1.json()["version"] == 2
    etag = g1.headers.get("etag")
    assert etag
    assert "max-age=" in (g1.headers.get("cache-control") or "")

    g304 = client.get("/reels/api/channels/unsealedtombs/identity", headers={**isolated_channels["ut"], "If-None-Match": etag})
    assert g304.status_code == 304


def test_identity_scoped_key_isolation_and_settings_still_blocked(isolated_channels):
    client = isolated_channels["client"]
    client.put(
        "/reels/api/channels/unsealedtombs/identity",
        json=_sample_identity("unsealedtombs"),
        headers=isolated_channels["ut"],
    )
    client.put(
        "/reels/api/channels/taaraf/identity",
        json=_sample_identity("taaraf", language="ar", publishing="auto"),
        headers=isolated_channels["ta"],
    )

    # Cross-channel GET & PUT denied on both route prefixes.
    for prefix in ("/reels/api/channels", "/channels"):
        assert client.get(f"{prefix}/taaraf/identity", headers=isolated_channels["ut"]).status_code == 403
        assert client.put(f"{prefix}/taaraf/identity", json=_sample_identity("taaraf"), headers=isolated_channels["ut"]).status_code == 403
        assert client.get(f"{prefix}/unsealedtombs/identity", headers=isolated_channels["ta"]).status_code == 403

    # Independent docs returned to each owner.
    assert client.get("/channels/unsealedtombs/identity", headers=isolated_channels["ut"]).json()["language"] == "en"
    assert client.get("/channels/taaraf/identity", headers=isolated_channels["ta"]).json()["language"] == "ar"

    # Channel settings PUT must STILL be forbidden for scoped channel keys.
    r_settings = client.put(
        "/reels/api/channels/unsealedtombs",
        json={"display_name": "Hacked"},
        headers=isolated_channels["ut"],
    )
    assert r_settings.status_code == 403
    assert r_settings.json()["error_code"] == "SCOPE_FORBIDDEN"


def test_identity_validation_returns_422_naming_field(isolated_channels):
    client = isolated_channels["client"]
    cases = [
        ("palette.accent", lambda d: d["palette"].__setitem__("accent", "#2E5F")),
        ("palette.highlight", lambda d: d["palette"].pop("highlight")),
        ("caption.position", lambda d: d["caption"].__setitem__("position", "left")),
        ("caption.highlight_color", lambda d: d["caption"].__setitem__("highlight_color", "yellow")),
        ("thread.color", lambda d: d["thread"].__setitem__("color", "#GGGGGG")),
        ("background_prompt", lambda d: d.__setitem__("background_prompt", "missing placeholders")),
        ("publishing", lambda d: d.__setitem__("publishing", "sometimes")),
        ("cadence.time", lambda d: d["cadence"].__setitem__("time", "25:99")),
        ("cadence.timezone", lambda d: d["cadence"].__setitem__("timezone", "Mars/Olympus")),
        ("layer_order", lambda d: d.__setitem__("layer_order", [])),
        ("typography.caption", lambda d: d["typography"].pop("caption")),
    ]
    for field_name, mutator in cases:
        bad = _sample_identity("unsealedtombs")
        mutator(bad)
        r = client.put("/reels/api/channels/unsealedtombs/identity", json=bad, headers=isolated_channels["ut"])
        assert r.status_code == 422, f"{field_name}: expected 422, got {r.status_code} ({r.text})"
        body = r.json()
        assert field_name in body.get("field", "") or field_name in body.get("error", ""), (
            f"Expected offending field '{field_name}' in 422 response: {body}"
        )


def test_identity_missing_warns_without_blocking_render_and_manual_warns_on_schedule(isolated_channels):
    w_missing = reels_routes._channel_identity_warnings({"channel_id": "unsealedtombs"})
    assert len(w_missing) == 1
    assert w_missing[0]["code"] == "IDENTITY_MISSING"
    assert "unsealedtombs" in w_missing[0]["message"]

    # After registering manual publishing identity: render warning clears, schedule advisory appears.
    channels.put_channel_identity("unsealedtombs", _sample_identity("unsealedtombs", publishing="manual"))
    assert reels_routes._channel_identity_warnings({"channel_id": "unsealedtombs"}) == []

    sched_warn = reels_routes._channel_publishing_warnings("unsealedtombs", is_schedule=True)
    assert len(sched_warn) == 1
    assert sched_warn[0]["code"] == "PUBLISHING_MANUAL_ADVISORY"
    assert reels_routes._channel_publishing_warnings("unsealedtombs", is_schedule=False) == []
