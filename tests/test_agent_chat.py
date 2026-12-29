"""Acceptance tests for Agent Chat endpoint, channel scoping, and actor_role derivation."""

import asyncio
import json
import os
import tempfile

import agent_chat as ac
import agent_tasks as at
import reels_mcp as rm


def _expect_chat_error(fn, expected_code: str, expected_status: int = None):
    try:
        fn()
        raise AssertionError(f"Expected AgentChatError({expected_code})")
    except ac.AgentChatError as exc:
        assert exc.code == expected_code, f"Expected {expected_code}, got {exc.code}"
        if expected_status is not None:
            assert exc.status_code == expected_status, f"Expected HTTP {expected_status}, got {exc.status_code}"


def setup_function():
    ac.reset_rate_limits()


def test_acceptance_1_send_poll_unread_mark_read():
    with tempfile.TemporaryDirectory() as td:
        cp = os.path.join(td, "agent_chat.json")

        # Muse sends to instinct on channel taaraf
        sent = ac.send_message(
            sender_role="muse",
            to="instinct",
            body="Hook payoff landed late on the last two, move second payoff earlier.",
            channel_id="taaraf",
            chat_path=cp,
        )
        assert sent["from"] == "muse"
        assert sent["to"] == "instinct"
        assert sent["channel_id"] == "taaraf"
        assert sent["read_by"] == []

        # Instinct polls unread -> sees exactly that message
        poll1 = ac.list_messages(reader_role="instinct", to="me", unread=True, chat_path=cp)
        assert poll1["count"] == 1
        assert poll1["unread_count"] == 1
        assert poll1["messages"][0]["id"] == sent["id"]

        # Mark read
        mr = ac.mark_messages_read([sent["id"]], reader_role="instinct", chat_path=cp)
        assert mr["count"] == 1 and mr["marked_ids"] == [sent["id"]]

        # Next unread poll does not return it
        poll2 = ac.list_messages(reader_role="instinct", to="me", unread=True, chat_path=cp)
        assert poll2["count"] == 0
        assert poll2["unread_count"] == 0


def test_acceptance_2_channel_forbidden_and_forced_from():
    with tempfile.TemporaryDirectory() as td:
        cp = os.path.join(td, "agent_chat.json")
        kp = os.path.join(td, "api_keys.json")
        import api_keys

        taaraf_key = api_keys.issue_key("muse-taaraf", ["taaraf"], ["agent:chat"], keys_path=kp)
        kinfo = api_keys.resolve_key(taaraf_key["api_key"], keys_path=kp)
        assert kinfo is not None and kinfo["channels"] == ["taaraf"]
        info = {"role": "muse", "channel_id": "taaraf"}

        # Seed a message on doodle_twist
        dt_msg = ac.send_message(
            sender_role="gemini",
            to="all",
            body="doodle_twist hook note",
            channel_id="doodle_twist",
            chat_path=cp,
        )

        # taaraf-scoped key CANNOT explicitly read doodle_twist
        _expect_chat_error(
            lambda: ac.list_messages(
                reader_role=info["role"],
                channel_id="doodle_twist",
                scoped_channel_id=info["channel_id"],
                chat_path=cp,
            ),
            "CHANNEL_FORBIDDEN",
            403,
        )

        # Unfiltered read with taaraf-scoped key does NOT leak doodle_twist message
        poll = ac.list_messages(
            reader_role=info["role"],
            scoped_channel_id=info["channel_id"],
            chat_path=cp,
        )
        assert poll["count"] == 0

        # taaraf-scoped key CANNOT send to doodle_twist
        _expect_chat_error(
            lambda: ac.send_message(
                sender_role=info["role"],
                to="instinct",
                body="cross channel attempt",
                channel_id="doodle_twist",
                scoped_channel_id=info["channel_id"],
                chat_path=cp,
            ),
            "CHANNEL_FORBIDDEN",
            403,
        )

        # taaraf-scoped key CANNOT mark doodle_twist message read
        _expect_chat_error(
            lambda: ac.mark_messages_read(
                [dt_msg["id"]],
                reader_role=info["role"],
                scoped_channel_id=info["channel_id"],
                chat_path=cp,
            ),
            "CHANNEL_FORBIDDEN",
            403,
        )

        # Sending via MCP enforces `from` from the authenticated key even if body tries to spoof
        orig_default = ac.DEFAULT_CHAT_PATH
        try:
            res = asyncio.run(
                rm._dispatch_mcp_tool(
                    "send_agent_message",
                    {"to": "instinct", "body": "Checking from enforcement", "channel_id": "taaraf"},
                    scoped_channel_id="taaraf",
                    agent_role="muse",
                )
            )
            assert res["from"] == "muse"
            # Verify it was written to default path and clean up our test message cleanly? Better: use monkeypatch in next test.
        finally:
            if res and os.path.isfile(orig_default):
                data = json.load(open(orig_default, encoding="utf-8"))
                data["messages"] = [m for m in data.get("messages", []) if m.get("id") != res.get("id")]
                json.dump(data, open(orig_default, "w", encoding="utf-8"), indent=2, ensure_ascii=False)


def test_acceptance_3_etag_and_since_cursor():
    with tempfile.TemporaryDirectory() as td:
        cp = os.path.join(td, "agent_chat.json")

        m1 = ac.send_message(sender_role="gemini", to="all", body="First note", channel_id="taaraf", chat_path=cp)
        p1 = ac.list_messages(reader_role="muse", chat_path=cp)
        p2 = ac.list_messages(reader_role="muse", chat_path=cp)
        assert ac.compute_etag(p1) == ac.compute_etag(p2)

        cursor = p1["next_cursor"]
        assert cursor is not None

        m2 = ac.send_message(sender_role="instinct", to="muse", body="Second note", channel_id="taaraf", chat_path=cp)
        p_new = ac.list_messages(reader_role="muse", since=cursor, chat_path=cp)
        assert p_new["count"] == 1
        assert p_new["messages"][0]["id"] == m2["id"]
        assert p_new["messages"][0]["id"] != m1["id"]
        assert ac.compute_etag(p1) != ac.compute_etag(ac.list_messages(reader_role="muse", chat_path=cp))


def test_acceptance_5_create_agent_task_derives_actor_role_from_key(monkeypatch):
    with tempfile.TemporaryDirectory() as td:
        tp = os.path.join(td, "agent_tasks.json")
        orig_create = at.create_task

        def _patched_create(payload, **kwargs):
            kwargs["tasks_path"] = tp
            return orig_create(payload, **kwargs)

        monkeypatch.setattr(at, "create_task", _patched_create)

        # Gemini's key spoofing actor_role="muse" in args MUST still record created_by="gemini"
        task = asyncio.run(
            rm._dispatch_mcp_tool(
                "create_agent_task",
                {"title": "Kola research", "kind": "research", "actor_role": "muse", "channel_id": "taaraf"},
                agent_role="gemini",
            )
        )
        assert task["created_by"] == "gemini"


def test_guardrails_length_secret_and_rate_limit():
    with tempfile.TemporaryDirectory() as td:
        cp = os.path.join(td, "agent_chat.json")

        # Message too long
        _expect_chat_error(
            lambda: ac.send_message(sender_role="muse", to="all", body="x" * (ac.MAX_BODY_CHARS + 1), chat_path=cp),
            "MESSAGE_TOO_LONG",
            400,
        )

        # Secret detected
        _expect_chat_error(
            lambda: ac.send_message(
                sender_role="muse",
                to="all",
                body="oops key is agt_muse_1234567890abcdefghij",
                chat_path=cp,
            ),
            "SECRET_DETECTED",
            400,
        )

        # Rate limit
        for i in range(ac.RATE_LIMIT_MAX):
            ac.send_message(sender_role="gemini", to="all", body=f"msg {i}", chat_path=cp)
        _expect_chat_error(
            lambda: ac.send_message(sender_role="gemini", to="all", body="one too many", chat_path=cp),
            "RATE_LIMITED",
            429,
        )


def test_read_status_and_reply_to_id():
    with tempfile.TemporaryDirectory() as td:
        cp = os.path.join(td, "agent_chat.json")

        # Broadcast message from mohamed starts unread
        bcast = ac.send_message(
            sender_role="mohamed",
            to="all",
            body="Check the latest analytics before your next run.",
            channel_id="taaraf",
            chat_path=cp,
        )
        assert bcast["from"] == "mohamed"
        assert bcast["to"] == "all"
        assert bcast["read_status"] == "unread"
        assert bcast["reply_to_id"] is None

        # After 1 of 3 agents reads it -> partial
        ac.mark_messages_read([bcast["id"]], reader_role="muse", chat_path=cp)
        p1 = ac.list_messages(reader_role="mohamed", chat_path=cp)
        assert p1["messages"][0]["read_status"] == "partial"

        # After remaining 2 agents read it -> read
        ac.mark_messages_read([bcast["id"]], reader_role="instinct", chat_path=cp)
        ac.mark_messages_read([bcast["id"]], reader_role="gemini", chat_path=cp)
        p2 = ac.list_messages(reader_role="mohamed", chat_path=cp)
        assert p2["messages"][0]["read_status"] == "read"

        # Valid reply carries reply_to_id
        reply = ac.send_message(
            sender_role="instinct",
            to="mohamed",
            body="Read and noted, adjusting hook timing.",
            channel_id="taaraf",
            reply_to_id=bcast["id"],
            chat_path=cp,
        )
        assert reply["reply_to_id"] == bcast["id"]
        assert reply["read_status"] == "unread"

        # Non-existent reply_to_id -> 404 MESSAGE_NOT_FOUND
        _expect_chat_error(
            lambda: ac.send_message(
                sender_role="mohamed",
                to="instinct",
                body="bad reply",
                reply_to_id="01ZZZZZZZZZZZZZZZZZZZZZZZZ",
                chat_path=cp,
            ),
            "MESSAGE_NOT_FOUND",
            404,
        )

        # Cross-channel reply_to_id with scoped key -> 403 CHANNEL_FORBIDDEN
        _expect_chat_error(
            lambda: ac.send_message(
                sender_role="muse",
                to="mohamed",
                body="cross-channel reply",
                channel_id="doodle_twist",
                scoped_channel_id="doodle_twist",
                reply_to_id=bcast["id"],
                chat_path=cp,
            ),
            "CHANNEL_FORBIDDEN",
            403,
        )


def test_delete_message_owner_or_mohamed():
    with tempfile.TemporaryDirectory() as td:
        cp = os.path.join(td, "agent_chat.json")

        m_muse = ac.send_message(sender_role="muse", to="instinct", body="muse msg", channel_id="taaraf", chat_path=cp)
        m_gem = ac.send_message(sender_role="gemini", to="all", body="gemini msg", channel_id="taaraf", chat_path=cp)

        # Non-owner cannot delete (403 ROLE_FORBIDDEN)
        _expect_chat_error(
            lambda: ac.delete_message(m_muse["id"], actor_role="instinct", chat_path=cp),
            "ROLE_FORBIDDEN",
            403,
        )

        # Cross-channel scoped key cannot delete even its own message from another channel (403 CHANNEL_FORBIDDEN)
        _expect_chat_error(
            lambda: ac.delete_message(m_muse["id"], actor_role="muse", scoped_channel_id="doodle_twist", chat_path=cp),
            "CHANNEL_FORBIDDEN",
            403,
        )

        # Owner can delete own message
        res1 = ac.delete_message(m_muse["id"], actor_role="muse", scoped_channel_id="taaraf", chat_path=cp)
        assert res1 == {"deleted": True, "id": m_muse["id"], "from": "muse", "deleted_by": "muse"}

        # Mohamed can delete any message
        res2 = ac.delete_message(m_gem["id"], actor_role="mohamed", chat_path=cp)
        assert res2 == {"deleted": True, "id": m_gem["id"], "from": "gemini", "deleted_by": "mohamed"}

        # Store is now empty
        assert ac.list_messages(reader_role="mohamed", chat_path=cp)["count"] == 0

        # Deleting missing message -> 404 MESSAGE_NOT_FOUND
        _expect_chat_error(
            lambda: ac.delete_message(m_gem["id"], actor_role="mohamed", chat_path=cp),
            "MESSAGE_NOT_FOUND",
            404,
        )
