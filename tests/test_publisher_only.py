"""Comprehensive test suite for Publisher-Only Reels Studio."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import api_keys
import platform_ops
import reel_store


# ------------------------------------------------------------------ api_keys tests


def test_api_keys_pruned_scopes_and_update_in_place(tmp_path):
    store = str(tmp_path / "api_keys.json")

    # Removed production scopes must be rejected
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.issue_key("bad", ["taaraf"], ["render:final"], keys_path=store)

    issued = api_keys.issue_key(
        "Agent-A",
        ["taaraf"],
        ["channels:read", "reels:read", "publish:youtube"],
        keys_path=store,
    )
    raw_token = issued["api_key"]
    kid = issued["key_id"]
    assert raw_token.startswith("rsk_")

    # Verify initial access
    info = api_keys.resolve_key(raw_token, keys_path=store, touch_last_used=False)
    assert info is not None
    assert api_keys.has_channel_access(info, "taaraf") is True
    assert api_keys.has_channel_access(info, "unsealedtombs") is False
    assert api_keys.has_scope(info, "publish:youtube") is True
    assert api_keys.has_scope(info, "publish:delete") is False

    # Add channel & scope WITHOUT rotating secret token
    updated = api_keys.update_key(
        kid,
        add_channels=["unsealedtombs"],
        add_scopes=["publish:delete", "publish:schedule"],
        name="Agent-A-Updated",
        keys_path=store,
    )
    assert updated["name"] == "Agent-A-Updated"
    assert updated["channels"] == ["taaraf", "unsealedtombs"]
    assert "publish:delete" in updated["scopes"]
    assert "publish:schedule" in updated["scopes"]

    # Same secret token resolves with new permissions immediately
    info2 = api_keys.resolve_key(raw_token, keys_path=store, touch_last_used=False)
    assert info2 is not None
    assert info2["key_id"] == kid
    assert api_keys.has_channel_access(info2, "unsealedtombs") is True
    assert api_keys.has_scope(info2, "publish:delete") is True

    # Remove original channel
    updated2 = api_keys.update_key(
        kid,
        remove_channels=["taaraf"],
        remove_scopes=["publish:youtube"],
        keys_path=store,
    )
    assert updated2["channels"] == ["unsealedtombs"]
    assert "publish:youtube" not in updated2["scopes"]

    info3 = api_keys.resolve_key(raw_token, keys_path=store, touch_last_used=False)
    assert api_keys.has_channel_access(info3, "taaraf") is False
    assert api_keys.has_channel_access(info3, "unsealedtombs") is True

    # Cannot remove last remaining channel
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.update_key(kid, remove_channels=["unsealedtombs"], keys_path=store)

    # Cannot update revoked key
    assert api_keys.revoke_key(kid, keys_path=store) is True
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.update_key(kid, name="nope", keys_path=store)


def test_required_scopes_mapping():
    assert api_keys.required_scope_for_request("PATCH", "/reels/api/keys/rk_123") == "__owner__"
    assert api_keys.required_scope_for_request("POST", "/reels/api/keys") == "__owner__"
    assert api_keys.required_scope_for_request("POST", "/reels/api/channels/taaraf/youtube/oauth/start") == "__owner__"
    assert api_keys.required_scope_for_request("DELETE", "/reels/api/channels/taaraf/youtube/token") == "__owner__"
    assert "channels:oauth:manage" not in api_keys.ALL_SCOPES_SET
    assert api_keys.required_scope_for_request("POST", "/reels/api/r1/reschedule") == "publish:schedule"


def test_youtube_upload_call_signature_matches():
    import inspect
    import youtube_upload

    sig = inspect.signature(youtube_upload.upload_video)
    assert "thumbnail" in sig.parameters
    assert "publish_at" in sig.parameters
    assert "channel_id" in sig.parameters
    assert api_keys.required_scope_for_request("DELETE", "/reels/api/r1") == "reels:delete"
    assert api_keys.required_scope_for_request("POST", "/reels/mcp") == "mcp:access"
    assert api_keys.required_scope_for_mcp_tool("upload_reel", {"platform": "instagram"}) == "publish:instagram"
    assert api_keys.required_scope_for_mcp_tool("reschedule_reel", {}) == "publish:schedule"
    assert api_keys.required_scope_for_mcp_tool("delete_reel", {"platforms": ["youtube"]}) == "publish:delete"
    assert api_keys.required_scope_for_mcp_tool("delete_reel", {}) == "reels:delete"
    assert api_keys.required_scope_for_request("DELETE", "/reels/api/r1/youtube") == "publish:youtube:delete"
    assert api_keys.required_scope_for_mcp_tool("delete_youtube_video", {"reel_id": "r1", "confirm": True}) == "publish:youtube:delete"


def test_delete_youtube_only_endpoint_and_mcp(tmp_path, monkeypatch):
    os.environ.setdefault("REELS_API_KEY", "test_master_key_1234567890_abcdef")
    import server

    keys_store = str(tmp_path / "keys.json")
    monkeypatch.setattr(api_keys, "DEFAULT_KEYS_PATH", keys_store)
    monkeypatch.setattr(server, "API_KEY", "test_master_key_1234567890_abcdef")
    monkeypatch.setattr(reel_store, "REELS_DIR", str(tmp_path / "reels"))

    client = TestClient(server.app)
    master_hdr = {"Authorization": "Bearer test_master_key_1234567890_abcdef"}

    # Key with upload scope ONLY (must NOT be allowed to delete YouTube video)
    ck_up = client.post(
        "/reels/api/keys",
        headers=master_hdr,
        json={"name": "UploadOnly", "channels": ["taaraf"], "scopes": ["publish:youtube", "mcp:access"]},
    )
    up_hdr = {"Authorization": f"Bearer {ck_up.json()['api_key']}"}

    # Key with dedicated delete scope
    ck_del = client.post(
        "/reels/api/keys",
        headers=master_hdr,
        json={"name": "YtDeleter", "channels": ["taaraf"], "scopes": ["publish:youtube:delete", "mcp:access"]},
    )
    del_hdr = {"Authorization": f"Bearer {ck_del.json()['api_key']}"}

    # Reel WITHOUT YouTube URL -> 409
    reel_store.save_reel({
        "reel_id": "no_yt_reel",
        "channel_id": "taaraf",
        "title": "No YT",
        "status": "pending",
    })
    assert client.delete("/reels/api/no_yt_reel/youtube?confirm=true", headers=del_hdr).status_code == 409

    # Reel WITH YouTube URL + cover + schedule
    rdir = reel_store.reel_dir("yt_del_reel")
    os.makedirs(rdir, exist_ok=True)
    with open(os.path.join(rdir, "cover.webp"), "wb") as f:
        f.write(b"RIFFwebp")
    reel_store.save_reel({
        "reel_id": "yt_del_reel",
        "channel_id": "taaraf",
        "title": "YT Reel",
        "status": "scheduled",
        "scheduled_at": "2026-12-31T20:00:00Z",
        "cover_file": "cover.webp",
        "youtube_url": "https://www.youtube.com/shorts/abcdefghijk",
        "facebook_url": "https://www.facebook.com/reel/123456",
        "publish_results": {"youtube": {"url": "https://www.youtube.com/shorts/abcdefghijk", "via": "api"}},
    })

    # Upload-only key gets 403 SCOPE_FORBIDDEN (separate permission!)
    r_forbidden_key = client.delete("/reels/api/yt_del_reel/youtube?confirm=true", headers=up_hdr)
    assert r_forbidden_key.status_code == 403
    assert r_forbidden_key.json()["error_code"] == "SCOPE_FORBIDDEN"

    # confirm=true is mandatory -> 400
    assert client.delete("/reels/api/yt_del_reel/youtube", headers=del_hdr).status_code == 400
    assert client.delete("/reels/api/yt_del_reel/youtube?confirm=false", headers=del_hdr).status_code == 400

    # Missing youtube.force-ssl scope on token -> 403
    with patch("youtube_upload.has_comments_scope", return_value=False):
        r_noscope = client.delete("/reels/api/yt_del_reel/youtube?confirm=true", headers=del_hdr)
        assert r_noscope.status_code == 403

    # Happy path -> 200 {youtube_video_id, deleted: true}
    with patch("youtube_upload.has_comments_scope", return_value=True), \
         patch("youtube_upload.delete_video", return_value={"video_id": "abcdefghijk", "deleted": True, "via": "api"}) as mock_del:
        r_ok = client.delete("/reels/api/yt_del_reel/youtube?confirm=true", headers=del_hdr)
        assert r_ok.status_code == 200
        assert r_ok.json() == {"youtube_video_id": "abcdefghijk", "deleted": True}
        assert mock_del.called

    # Verify post-state: status='deleted', scheduled_at=None, everything else preserved
    after = reel_store.read_reel("yt_del_reel")
    assert after["publish_results"]["youtube"]["status"] == "deleted"
    assert after["scheduled_at"] is None
    assert after["facebook_url"] == "https://www.facebook.com/reel/123456"
    assert after["cover_file"] == "cover.webp"
    assert os.path.isfile(os.path.join(rdir, "cover.webp"))

    # MCP tool upload-only key blocked, deleter key succeeds
    mcp_deny = client.post("/reels/mcp", headers=up_hdr, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "delete_youtube_video", "arguments": {"reel_id": "yt_del_reel", "confirm": True}},
    })
    assert mcp_deny.json()["result"]["isError"] is True
    assert "publish:youtube:delete" in mcp_deny.json()["result"]["content"][0]["text"]

    with patch("youtube_upload.has_comments_scope", return_value=True), \
         patch("youtube_upload.delete_video", return_value={"video_id": "abcdefghijk", "deleted": True, "via": "api"}):
        mcp_ok = client.post("/reels/mcp", headers=del_hdr, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "delete_youtube_video", "arguments": {"reel_id": "yt_del_reel", "confirm": True}},
        })
        assert mcp_ok.json()["result"]["isError"] is False
        assert json.loads(mcp_ok.json()["result"]["content"][0]["text"]) == {"youtube_video_id": "abcdefghijk", "deleted": True}


# ------------------------------------------------------------------ reel_store security tests


def test_ssrf_and_local_path_validation(tmp_path):
    for bad_url in (
        "file:///etc/passwd",
        "http://localhost/video.mp4",
        "http://127.0.0.1:8000/video.mp4",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/video.mp4",
    ):
        ok, _ = reel_store._is_safe_remote_url(bad_url)
        assert ok is False, f"Expected SSRF block for {bad_url}"

    with pytest.raises(PermissionError):
        reel_store.validate_local_path("/etc/passwd", allowed_exts=(".mp4",), max_bytes=1024 * 1024)

    env_path = os.path.join(ROOT, ".env")
    if os.path.isfile(env_path):
        with pytest.raises(PermissionError):
            reel_store.validate_local_path(env_path, allowed_exts=(".mp4", ".env"), max_bytes=1024 * 1024)


def test_cover_auto_compresses_to_webp(tmp_path, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(reel_store, "REELS_DIR", str(tmp_path / "reels"))
    src = tmp_path / "big.png"
    img = Image.new("RGB", (1440, 2560), color=(40, 90, 160))
    img.save(src, format="PNG")

    saved_name = reel_store.save_cover_file("thumb_test_01", str(src), original_filename="big.png")
    assert saved_name == "cover.webp"
    out_path = os.path.join(reel_store.reel_dir("thumb_test_01"), saved_name)
    assert os.path.isfile(out_path)
    with Image.open(out_path) as out_im:
        assert out_im.format == "WEBP"
        assert out_im.width <= reel_store.COVER_MAX_WIDTH


# ------------------------------------------------------------------ platform_ops tests


def test_partial_delete_and_full_purge(tmp_path, monkeypatch):
    monkeypatch.setattr(reel_store, "REELS_DIR", str(tmp_path / "reels"))
    rid = "test_del_01"
    rdir = reel_store.reel_dir(rid)
    os.makedirs(rdir, exist_ok=True)
    with open(os.path.join(rdir, "cover.jpg"), "wb") as f:
        f.write(b"\xff\xd8\xff\xd9")

    reel_store.save_reel({
        "reel_id": rid,
        "channel_id": "taaraf",
        "title": "Delete Test",
        "status": "published",
        "cover_file": "cover.jpg",
        "youtube_url": "https://youtu.be/abcdefghijk",
        "facebook_url": "https://www.facebook.com/reel/1234567890",
    })

    with patch("youtube_upload.delete_video", return_value={"deleted": True, "via": "api"}) as mock_yt:
        res1 = platform_ops.delete_reel_platforms(rid, platforms=["youtube"])
        assert res1["ok"] is True
        assert res1["purged_from_server"] is False
        assert res1["remaining_platforms"] == ["facebook"]
        assert mock_yt.called

    # Still exists with cover & facebook_url
    after1 = reel_store.read_reel(rid)
    assert after1["youtube_url"] is None
    assert after1["facebook_url"] == "https://www.facebook.com/reel/1234567890"
    assert os.path.isfile(os.path.join(rdir, "cover.jpg"))

    # Deleting the last remaining platform purges directory & cover automatically
    with patch("meta_upload.delete_facebook_video", return_value={"deleted": True, "via": "api"}) as mock_fb:
        res2 = platform_ops.delete_reel_platforms(rid, platforms=["facebook"])
        assert res2["ok"] is True
        assert res2["purged_from_server"] is True
        assert res2["remaining_platforms"] == []
        assert mock_fb.called
    assert not os.path.isdir(rdir)


def test_instagram_scheduled_temp_video_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(reel_store, "REELS_DIR", str(tmp_path / "reels"))
    rid = "test_ig_sched_01"
    fake_vid = tmp_path / "input.mp4"
    fake_vid.write_bytes(b"fake-mp4-data")

    reel_store.save_reel({
        "reel_id": rid,
        "channel_id": "taaraf",
        "title": "IG Scheduled",
        "status": "pending",
    })

    future_iso = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fake_channel = {
        "id": "taaraf",
        "enabled_platforms": {"youtube": False, "facebook": False, "instagram": True, "tiktok": False},
    }
    with patch("channels.get_channel", return_value=fake_channel):
        pub_res = platform_ops.publish_reel_video(rid, str(fake_vid), ["instagram"], scheduled_at=future_iso)
    assert pub_res["ok"] is True
    assert pub_res["reel"]["pending_ig_video"] is True
    assert os.path.isfile(reel_store.ig_pending_video_path(rid))

    # Move schedule to the past and run scheduler
    meta = reel_store.read_reel(rid)
    meta["ig_scheduled_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    reel_store.save_reel(meta)

    with patch("meta_upload.upload_instagram_reel", return_value={"id": "999", "url": "https://www.instagram.com/reel/abc/"}):
        processed = platform_ops.process_due_instagram_schedules()

    assert len(processed) == 1
    assert processed[0]["ok"] is True
    # Temp video must be deleted immediately after publishing
    assert not os.path.isfile(reel_store.ig_pending_video_path(rid))
    final_meta = reel_store.read_reel(rid)
    assert final_meta["pending_ig_video"] is False
    assert final_meta["instagram_url"] == "https://www.instagram.com/reel/abc/"
    assert final_meta["status"] == "published"


# ------------------------------------------------------------------ FastAPI HTTP integration tests


def test_server_endpoints_and_key_editing(tmp_path, monkeypatch):
    os.environ.setdefault("REELS_API_KEY", "test_master_key_1234567890_abcdef")
    import server

    keys_store = str(tmp_path / "keys.json")
    monkeypatch.setattr(api_keys, "DEFAULT_KEYS_PATH", keys_store)
    monkeypatch.setattr(server, "API_KEY", "test_master_key_1234567890_abcdef")

    client = TestClient(server.app)
    master_hdr = {"Authorization": "Bearer test_master_key_1234567890_abcdef"}

    # Health check
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["mode"] == "publisher_only"

    # Web UI HTML
    ui = client.get("/reels")
    assert ui.status_code == 200
    assert "Publisher Only" in ui.text

    # Create scoped key via master key
    ck = client.post(
        "/reels/api/keys",
        headers=master_hdr,
        json={
            "name": "ScopedBot",
            "channels": ["taaraf"],
            "scopes": ["channels:read", "reels:read", "mcp:access"],
        },
    )
    assert ck.status_code == 201
    bot_key = ck.json()["api_key"]
    bot_id = ck.json()["key_id"]
    bot_hdr = {"Authorization": f"Bearer {bot_key}"}

    # Scoped key cannot edit keys (owner-only)
    forbidden = client.patch(f"/reels/api/keys/{bot_id}", headers=bot_hdr, json={"add_channels": ["unsealedtombs"]})
    assert forbidden.status_code == 403

    # /upload HTML is accessible so owner can enter master key, but /uploads/* API is master-key only
    assert client.get("/upload").status_code == 200
    assert client.get("/uploads/list").status_code == 401
    assert client.get("/uploads/list", headers=bot_hdr).status_code == 403
    assert client.get("/uploads/list", headers=master_hdr).status_code == 200

    # Scoped key cannot access unsealedtombs
    assert client.get("/reels/api/channels/unsealedtombs", headers=bot_hdr).status_code == 403

    # Master key adds unsealedtombs in place WITHOUT rotating token
    patched = client.patch(
        f"/reels/api/keys/{bot_id}",
        headers=master_hdr,
        json={"add_channels": ["unsealedtombs"]},
    )
    assert patched.status_code == 200
    assert patched.json()["key"]["channels"] == ["taaraf", "unsealedtombs"]

    # Same bot key immediately gains access to unsealedtombs
    assert client.get("/reels/api/channels/unsealedtombs", headers=bot_hdr).status_code == 200

    # MCP tools/list returns clean publisher-only toolset
    mcp_res = client.post("/reels/mcp", headers=bot_hdr, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert mcp_res.status_code == 200
    tool_names = {t["name"] for t in mcp_res.json()["result"]["tools"]}
    assert "upload_reel" in tool_names
    assert "reschedule_reel" in tool_names
    assert "delete_reel" in tool_names
    assert "render_reel" not in tool_names
