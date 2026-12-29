"""Tests for unified granular API keys (rsk_*) and removal of legacy chk_*/agt_* keys."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import api_keys
import agent_tasks
import channels


def test_issue_resolve_revoke_delete_and_hash_only(tmp_path):
    kp = str(tmp_path / "api_keys.json")
    issued = api_keys.issue_key(
        name="taaraf-bot",
        channels=["taaraf"],
        scopes=["channels:read", "render:proxy"],
        expires_at=(datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        keys_path=kp,
    )
    raw = issued["api_key"]
    assert raw.startswith("rsk_")
    assert issued["channels"] == ["taaraf"]
    assert issued["scopes"] == ["channels:read", "render:proxy"]

    # On-disk record must never store plaintext key
    raw_disk = open(kp, "r", encoding="utf-8").read()
    assert raw not in raw_disk
    stored = json.loads(raw_disk)
    assert len(stored) == 1
    assert "key_hash" in stored[0]

    # list_keys must strip key_hash
    listed = api_keys.list_keys(keys_path=kp)
    assert len(listed) == 1
    assert "key_hash" not in listed[0]
    assert "api_key" not in listed[0]

    # resolve_key works for valid rsk_ key
    info = api_keys.resolve_key(raw, keys_path=kp)
    assert info is not None
    assert info["key_id"] == issued["key_id"]
    assert info["name"] == "taaraf-bot"
    assert info["last_used_at"] is not None
    assert api_keys.has_scope(info, "render:proxy") is True
    assert api_keys.has_scope(info, "render:final") is False
    assert api_keys.has_channel_access(info, "taaraf") is True
    assert api_keys.has_channel_access(info, "doodle_twist") is False

    # Legacy prefixes must always be rejected
    assert api_keys.resolve_key("chk_taaraf_secret123456", keys_path=kp) is None
    assert api_keys.resolve_key("agt_muse_secret123456", keys_path=kp) is None

    # Revoke invalidates resolution
    assert api_keys.revoke_key(issued["key_id"], keys_path=kp) is True
    assert api_keys.resolve_key(raw, keys_path=kp) is None

    # Delete removes record completely
    assert api_keys.delete_key(issued["key_id"], keys_path=kp) is True
    assert api_keys.list_keys(keys_path=kp) == []


def test_validation_rejects_bad_inputs(tmp_path):
    kp = str(tmp_path / "api_keys.json")
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.issue_key("", ["taaraf"], ["reels:read"], keys_path=kp)
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.issue_key("k1", [], ["reels:read"], keys_path=kp)
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.issue_key("k1", ["taaraf"], [], keys_path=kp)
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.issue_key("k1", ["taaraf"], ["not:a:real:scope"], keys_path=kp)
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with pytest.raises(api_keys.ApiKeyError):
        api_keys.issue_key("k1", ["taaraf"], ["reels:read"], expires_at=past, keys_path=kp)


def test_expired_key_rejected(tmp_path):
    kp = str(tmp_path / "api_keys.json")
    issued = api_keys.issue_key(
        name="short-lived",
        channels=["*"],
        scopes=["reels:read"],
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        keys_path=kp,
    )
    # Manually backdate expiry in store
    data = json.loads(open(kp, "r", encoding="utf-8").read())
    data[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    open(kp, "w", encoding="utf-8").write(json.dumps(data))

    assert api_keys.resolve_key(issued["api_key"], keys_path=kp) is None


def test_legacy_functions_removed():
    for fn in ("issue_channel_key", "list_channel_keys", "revoke_channel_key", "resolve_channel_from_key"):
        assert not hasattr(channels, fn), f"channels.{fn} should be removed"
    for fn in ("issue_agent_key", "list_agent_keys", "revoke_agent_key", "resolve_key_info", "DEFAULT_KEYS_PATH"):
        assert not hasattr(agent_tasks, fn), f"agent_tasks.{fn} should be removed"


def test_middleware_enforces_scopes_channels_and_rejects_legacy_keys(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server

    kp = str(tmp_path / "api_keys.json")
    monkeypatch.setattr(api_keys, "DEFAULT_KEYS_PATH", kp)

    proxy_key = api_keys.issue_key(
        name="proxy-only",
        channels=["taaraf"],
        scopes=["channels:read", "render:proxy", "reels:read"],
        keys_path=kp,
    )["api_key"]

    client = TestClient(server.app)

    # 1. Legacy chk_* and agt_* keys rejected with 401
    for legacy in ("chk_taaraf_oldsecret1234567890", "agt_muse_oldsecret1234567890"):
        r = client.get("/reels/api/channels", headers={"Authorization": f"Bearer {legacy}"})
        assert r.status_code == 401

    # 2. Allowed scope succeeds
    r_ok = client.get("/reels/api/channels", headers={"Authorization": f"Bearer {proxy_key}"})
    assert r_ok.status_code == 200

    # 3. Missing scope returns 403 SCOPE_FORBIDDEN
    r_pub = client.post(
        "/reels/api/sample-reel/publish/youtube",
        json={},
        headers={"Authorization": f"Bearer {proxy_key}"},
    )
    assert r_pub.status_code == 403
    assert r_pub.json()["error_code"] == "SCOPE_FORBIDDEN"
    assert r_pub.json()["required_scope"] == "publish:youtube"

    # 4. Disallowed channel returns 403 CHANNEL_FORBIDDEN
    r_ch = client.get(
        "/reels/api/channels/doodle_twist/identity",
        headers={"Authorization": f"Bearer {proxy_key}"},
    )
    assert r_ch.status_code == 403
    assert r_ch.json()["error_code"] == "CHANNEL_FORBIDDEN"

    # 5. Owner-only key management endpoints blocked for scoped keys
    r_keys = client.get("/reels/api/keys", headers={"Authorization": f"Bearer {proxy_key}"})
    assert r_keys.status_code == 403
    assert r_keys.json()["error_code"] == "OWNER_KEY_REQUIRED"

    # 6. Master key can list, create, revoke, and delete unified keys
    master_headers = {"Authorization": f"Bearer {server.API_KEY}"}
    r_list = client.get("/reels/api/keys", headers=master_headers)
    assert r_list.status_code == 200
    assert "scopes_catalog" in r_list.json()
    assert len(r_list.json()["keys"]) == 1

    r_create = client.post(
        "/reels/api/keys",
        json={
            "name": "yt-publisher",
            "channels": ["taaraf"],
            "scopes": ["publish:youtube"],
        },
        headers=master_headers,
    )
    assert r_create.status_code == 201
    new_kid = r_create.json()["key_id"]
    assert r_create.json()["api_key"].startswith("rsk_")

    r_del = client.delete(f"/reels/api/keys/{new_kid}", headers=master_headers)
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True


def test_mcp_dispatch_enforces_scopes_and_channels():
    import asyncio
    import reels_mcp

    limited_key = {
        "key_id": "rk_test123",
        "name": "limited-mcp",
        "channels": ["taaraf"],
        "scopes": ["mcp:access", "channels:read"],
        "is_master": False,
    }
    no_mcp_key = {
        "key_id": "rk_nomcp",
        "name": "no-mcp",
        "channels": ["*"],
        "scopes": ["channels:read"],
        "is_master": False,
    }

    # Missing mcp:access blocked
    with pytest.raises(ValueError, match="SCOPE_FORBIDDEN"):
        asyncio.run(
            reels_mcp._dispatch_mcp_tool(
                "list_channels",
                {},
                api_key_info=no_mcp_key,
            )
        )

    # Has mcp:access but missing publish:youtube blocked
    with pytest.raises(ValueError, match="SCOPE_FORBIDDEN"):
        asyncio.run(
            reels_mcp._dispatch_mcp_tool(
                "publish_reel",
                {"reel_id": "abc", "platform": "youtube"},
                api_key_info=limited_key,
            )
        )

    # Channel outside allow-list blocked
    with pytest.raises(ValueError, match="CHANNEL_FORBIDDEN"):
        asyncio.run(
            reels_mcp._dispatch_mcp_tool(
                "get_channel",
                {"channel_id": "doodle_twist"},
                api_key_info=limited_key,
            )
        )
