"""Acceptance tests for Agent Meeting Place (v4.8)."""

from __future__ import annotations

import os
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

import agent_tasks as at
import reels_capabilities


def test_lifecycle_claim_deliver_return_sign():
    with tempfile.TemporaryDirectory() as td:
        tp = os.path.join(td, "tasks.json")
        ad = os.path.join(td, "assets")

        # 1. Muse creates voice task; voice polls and claims; second claim 409s
        t = at.create_task({
            "title": "كهف البلورات القاتل",
            "kind": "voice",
            "reel_id": "crystal-cave",
            "topic": "Crystal cave heat",
            "hook": "٥٨ درجة جوه",
            "honesty_limits": ["الأرقام تقريبية"],
            "target_duration_sec": [45, 55],
        }, actor_role="muse", tasks_path=tp)
        assert t["status"] == "open" and t["assignee_role"] == "instinct" and t["version"] == 1

        polled = at.list_tasks(assignee_role="instinct", tasks_path=tp)
        assert len(polled["tasks"]) == 1 and polled["tasks"][0]["id"] == t["id"]

        claimed = at.claim_task(t["id"], actor_role="instinct", tasks_path=tp)
        assert claimed["status"] == "claimed" and claimed["claim"]["by"] == "instinct"

        # Second claim by another role gets 403/409
        try:
            at.claim_task(t["id"], actor_role="gemini", tasks_path=tp)
            raise AssertionError("Expected error on second claim")
        except at.AgentTaskError as exc:
            assert exc.status_code in (403, 409)

        # 2. Voice delivers script + VO binary, then Muse returns it with note
        delivered = at.deliver_task(
            t["id"],
            actor_role="voice",
            script_text="النسخة الأولى من السكربت",
            binary_content=b"RIFFfakewavdata",
            binary_ext=".wav",
            duration_sec=51.2,
            tasks_path=tp,
            assets_dir=ad,
        )
        assert delivered["status"] == "delivered"
        assert len(delivered["deliverables"]) == 2

        returned = at.return_task(
            t["id"],
            actor_role="muse",
            note="الذيل مقطوع",
            release_claim=False,
            tasks_path=tp,
        )
        assert returned["status"] == "returned"
        assert returned["thread"][-1]["text"] == "الذيل مقطوع"

        # Voice re-delivers and signs with stale version -> 409 VERSION_CONFLICT
        redelivered = at.deliver_task(
            t["id"],
            actor_role="voice",
            script_text="النسخة المعدلة",
            tasks_path=tp,
        )
        try:
            at.sign_task(
                t["id"],
                actor_role="voice",
                verdict="done",
                version_signed=delivered["version"],  # stale!
                tasks_path=tp,
            )
            raise AssertionError("Expected VERSION_CONFLICT")
        except at.AgentTaskError as exc:
            assert exc.code == "VERSION_CONFLICT" and exc.status_code == 409

        # Sign at current version succeeds and locks task immutable
        signed = at.sign_task(
            t["id"],
            actor_role="voice",
            verdict="done",
            version_signed=redelivered["version"],
            note="جاهز",
            tasks_path=tp,
        )
        assert signed["status"] == "signed_done"
        assert signed["signature"]["version_signed"] == redelivered["version"]

        # Follow-up mutation on signed task rejected TASK_IMMUTABLE
        try:
            at.deliver_task(t["id"], actor_role="voice", script_text="more", tasks_path=tp)
            raise AssertionError("Expected TASK_IMMUTABLE")
        except at.AgentTaskError as exc:
            assert exc.code == "TASK_IMMUTABLE" and exc.status_code == 409


def test_role_enforcement_and_keys():
    with tempfile.TemporaryDirectory() as td:
        tp = os.path.join(td, "tasks.json")
        kp = os.path.join(td, "keys.json")

        v_key = at.issue_agent_key("instinct", label="instinct", channel_id="taaraf", keys_path=kp)
        g_key = at.issue_agent_key("gemini", label="reviewer", keys_path=kp)
        assert at.resolve_role_from_key(v_key["api_key"], keys_path=kp) == "instinct"
        assert at.resolve_key_info(v_key["api_key"], keys_path=kp) == {"role": "instinct", "channel_id": "taaraf"}
        assert at.resolve_role_from_key(g_key["api_key"], keys_path=kp) == "gemini"
        assert at.resolve_role_from_key("bad-key", keys_path=kp) is None

        # Gemini can create a task and created_by is recorded as gemini
        g_task = at.create_task({"title": "Kola research idea", "kind": "research"}, actor_role="gemini", tasks_path=tp)
        assert g_task["created_by"] == "gemini"

        # Legacy 'voice' role input normalizes to 'instinct'
        assert at.normalize_role("voice") == "instinct"

        # Gemini cannot deliver a voice task
        t = at.create_task({"title": "voice job", "kind": "voice"}, actor_role="muse", tasks_path=tp)
        try:
            at.deliver_task(t["id"], actor_role="gemini", script_text="x", tasks_path=tp)
            raise AssertionError("Expected ROLE_FORBIDDEN")
        except at.AgentTaskError as exc:
            assert exc.code == "ROLE_FORBIDDEN" and exc.status_code == 403

        # Revoked key stops resolving
        assert at.revoke_agent_key(v_key["key_id"], keys_path=kp) is True
        assert at.resolve_role_from_key(v_key["api_key"], keys_path=kp) is None


def test_idempotency_cursor_etag_and_long_poll():
    with tempfile.TemporaryDirectory() as td:
        tp = os.path.join(td, "tasks.json")
        # Create 100 tasks and paginate with cursor — miss nothing
        ids_created = set()
        for i in range(100):
            t = at.create_task({"title": f"Task {i}", "kind": "voice"}, actor_role="muse", tasks_path=tp)
            ids_created.add(t["id"])

        seen = set()
        cursor = None
        while True:
            page = at.list_tasks(cursor=cursor, limit=25, tasks_path=tp)
            for item in page["tasks"]:
                assert item["id"] not in seen
                seen.add(item["id"])
            cursor = page["next_cursor"]
            if not cursor:
                break
        assert seen == ids_created

        # ETag deterministic
        p1 = at.list_tasks(limit=10, tasks_path=tp)
        p2 = at.list_tasks(limit=10, tasks_path=tp)
        assert at.compute_etag(p1) == at.compute_etag(p2)

        # Idempotency replay creates no duplicate deliverable
        first_id = next(iter(ids_created))
        d1 = at.deliver_task(first_id, actor_role="voice", script_text="abc", idem_key="idem-1", tasks_path=tp)
        d2 = at.deliver_task(first_id, actor_role="voice", script_text="abc", idem_key="idem-1", tasks_path=tp)
        assert len(d1["deliverables"]) == len(d2["deliverables"]) == 1

        # Long-poll wakes within 1s of a mutation
        tp2 = os.path.join(td, "lp_tasks.json")
        result_holder = {}
        def waiter():
            t0 = time.monotonic()
            result_holder["res"] = at.list_tasks(wait_sec=5.0, tasks_path=tp2)
            result_holder["elapsed"] = time.monotonic() - t0
        th = threading.Thread(target=waiter)
        th.start()
        time.sleep(0.2)
        at.create_task({"title": "wakeup", "kind": "voice"}, actor_role="muse", tasks_path=tp2)
        th.join(timeout=3.0)
        assert result_holder["res"]["count"] == 1
        assert result_holder["elapsed"] < 1.5


def test_lease_expiry_and_capabilities():
    with tempfile.TemporaryDirectory() as td:
        tp = os.path.join(td, "tasks.json")
        t = at.create_task({"title": "expiring", "kind": "voice"}, actor_role="muse", tasks_path=tp)
        at.claim_task(t["id"], actor_role="voice", lease_seconds=60, tasks_path=tp)
        # Force lease expiration in store
        store = at._read_store(tp)
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        store["tasks"][0]["claim"]["lease_expires_at"] = past
        at._write_store(tp, store)

        refreshed = at.get_task(t["id"], tasks_path=tp)
        assert refreshed["status"] == "open"
        assert refreshed["claim"] is None
        assert any("Lease expired" in a["note"] for a in refreshed["audit"])

    caps = reels_capabilities.SERVER_CAPABILITIES
    assert caps["version"] == reels_capabilities.STUDIO_VERSION
    assert "TASK_ALREADY_CLAIMED" in caps["agent_tasks"]["errors"]
    assert "VERSION_CONFLICT" in caps["agent_tasks"]["errors"]
    assert "ROLE_FORBIDDEN" in caps["agent_tasks"]["errors"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS: {name}")
    print("ALL AGENT TASKS TESTS PASSED")
