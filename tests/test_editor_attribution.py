import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import api_keys
import channels
import reels_capabilities
import reels_mcp
import reels_routes


class _FakeRequest:
    def __init__(self, body=None, headers=None):
        self._body = body
        self.headers = headers or {}
        self.client = mock.Mock(host="127.0.0.1")

    async def json(self):
        return self._body


def _resp_status(res):
    return res.status_code if hasattr(res, "status_code") else 200


def _resp_json(res):
    if hasattr(res, "body"):
        return json.loads(res.body.decode("utf-8"))
    return res


def _create_rest(reel_id, editor="", channel_id="taaraf", headers=None, title="Test"):
    return asyncio.run(
        reels_routes.api_create_reel(
            request=_FakeRequest(headers=headers or {}),
            reel_id=reel_id,
            editor=editor,
            channel_id=channel_id,
            title=title,
            category="",
            description="",
            hashtags="#shorts #reels",
            script_text="",
            thumb_prompt="",
            post_prompt="",
            background_source="",
            bg_prompt="",
            art_style="",
            caption_style="lalezar_pop",
            audience_tone="curious-documentary",
            format="reel",
            template_id="",
            bgm_track="",
            bgm_offset_sec="0",
            cover_mode="keep",
            hook_line1="",
            hook_line2="",
            publish_mode="render_only",
            publish_platforms="",
            scheduled_at="",
            force=False,
            vo_file=None,
            script_file=None,
            thumb_prompt_file=None,
            thumb_file=None,
            video_file=None,
        )
    )


def _mcp_call(payload, headers=None):
    req = _FakeRequest(body=payload, headers=headers or {})
    res = asyncio.run(reels_mcp.mcp_jsonrpc_endpoint(req))
    return _resp_json(res)


class EditorAttributionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reels_dir = os.path.join(self.tmp.name, "reels")
        self.viedit_dir = os.path.join(self.tmp.name, "viedit_projects")
        os.makedirs(self.reels_dir, exist_ok=True)
        os.makedirs(self.viedit_dir, exist_ok=True)

        self.patchers = [
            mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir),
            mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir),
            mock.patch.object(channels, "CHANNELS_PATH", os.path.join(self.tmp.name, "channels.json")),
            mock.patch.object(api_keys, "DEFAULT_KEYS_PATH", os.path.join(self.tmp.name, "api_keys.json")),
        ]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self.tmp.cleanup()

    def test_rest_create_requires_editor_for_new_reel(self):
        res = _create_rest("no-editor-reel")
        self.assertEqual(_resp_status(res), 400)
        body = _resp_json(res)
        self.assertEqual(body.get("code"), "EDITOR_REQUIRED")
        self.assertFalse(os.path.exists(os.path.join(self.reels_dir, "no-editor-reel")))

    def test_rest_create_with_editor_persists_and_exposes_in_get_and_brief(self):
        res = _create_rest("claude-reel", editor="claude-code", title="Claude Reel")
        self.assertEqual(_resp_status(res), 200)
        data = _resp_json(res)
        self.assertEqual(data["reel"]["editor"], "claude-code")

        got = _resp_json(asyncio.run(reels_routes.api_get_reel("claude-reel")))
        self.assertEqual(got["editor"], "claude-code")

        brief = reels_routes._brief_payload("claude-reel")
        self.assertEqual(brief["editor"], "claude-code")
        self.assertEqual(brief["reel"]["editor"], "claude-code")

    def test_rest_create_with_header_fallback(self):
        res = _create_rest("gemini-reel", headers={"X-Reel-Editor": "gemini-agent"}, title="Gemini Reel")
        self.assertEqual(_resp_status(res), 200)
        self.assertEqual(_resp_json(res)["reel"]["editor"], "gemini-agent")

    def test_rest_create_update_preserves_or_updates_editor(self):
        res1 = _create_rest("existing-reel", editor="codex", title="V1")
        self.assertEqual(_resp_status(res1), 200)

        # Updating without editor preserves existing editor
        res2 = _create_rest("existing-reel", title="V2")
        self.assertEqual(_resp_status(res2), 200)
        self.assertEqual(_resp_json(res2)["reel"]["editor"], "codex")

        # Updating with new editor updates it
        res3 = _create_rest("existing-reel", editor="hermes")
        self.assertEqual(_resp_status(res3), 200)
        self.assertEqual(_resp_json(res3)["reel"]["editor"], "hermes")

    def test_put_update_editor_and_rejects_too_long(self):
        _create_rest("put-reel", editor="claude-code")
        res_ok = asyncio.run(reels_routes.api_update_reel("put-reel", _FakeRequest(body={"editor": "gemini"})))
        self.assertEqual(_resp_status(res_ok), 200)
        self.assertEqual(_resp_json(res_ok)["editor"], "gemini")

        res_bad = asyncio.run(reels_routes.api_update_reel("put-reel", _FakeRequest(body={"editor": "x" * 65})))
        self.assertEqual(_resp_status(res_bad), 400)
        self.assertIn("64", _resp_json(res_bad)["error"])

    def test_list_filters_by_editor_case_insensitive_and_exposes_stats_editors(self):
        _create_rest("r1", editor="claude-code")
        _create_rest("r2", editor="gemini")

        data = asyncio.run(reels_routes.api_list_reels(editor="CLAUDE-CODE"))
        self.assertEqual([r["reel_id"] for r in data["reels"]], ["r1"])
        self.assertEqual(data["stats"]["total"], 1)
        self.assertEqual(data["stats"]["counts"]["draft"], 1)
        self.assertEqual(data["stats"]["editors"], ["claude-code", "gemini"])

    def test_mcp_initialize_and_tools_list_advertise_editor(self):
        init_res = _mcp_call(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
        )
        instructions = init_res["result"].get("instructions", "")
        self.assertIn("editor", instructions)
        self.assertIn("X-Reel-Editor", instructions)

        tools_res = _mcp_call({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = {t["name"]: t for t in tools_res["result"]["tools"]}
        self.assertIn("editor", tools["create_reel"]["inputSchema"]["required"])
        self.assertIn("editor", tools["list_reels"]["inputSchema"]["properties"])

    def test_mcp_create_and_list_reels_with_editor_and_header(self):
        bad_res = _mcp_call(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "create_reel", "arguments": {"reel_id": "mcp-no-ed"}},
            }
        )
        self.assertTrue(bad_res["result"]["isError"])
        self.assertFalse(os.path.exists(os.path.join(self.reels_dir, "mcp-no-ed")))

        ok1 = _mcp_call(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "create_reel", "arguments": {"reel_id": "mcp-ed-1", "editor": "codex", "channel_id": "taaraf"}},
            }
        )
        self.assertFalse(ok1["result"].get("isError", False))
        p1 = json.loads(ok1["result"]["content"][0]["text"])
        self.assertEqual(p1["reel"]["editor"], "codex")

        ok2 = _mcp_call(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": "create_reel", "arguments": {"reel_id": "mcp-ed-2", "channel_id": "taaraf"}},
            },
            headers={"X-Reel-Editor": "hermes"},
        )
        self.assertFalse(ok2["result"].get("isError", False))
        p2 = json.loads(ok2["result"]["content"][0]["text"])
        self.assertEqual(p2["reel"]["editor"], "hermes")

        lst = _mcp_call(
            {
                "jsonrpc": "2.0",
                "id": 13,
                "method": "tools/call",
                "params": {"name": "list_reels", "arguments": {"editor": "HERMES"}},
            }
        )
        self.assertFalse(lst["result"].get("isError", False))
        lp = json.loads(lst["result"]["content"][0]["text"])
        self.assertEqual([r["reel_id"] for r in lp["reels"]], ["mcp-ed-2"])

    def test_capabilities_and_system_manifest_include_editor_attribution(self):
        cap = asyncio.run(reels_capabilities.api_server_capabilities())
        self.assertEqual(cap["version"], reels_capabilities.STUDIO_VERSION)
        self.assertTrue(cap["editor_attribution"]["required_on_create"])

        sys_data = asyncio.run(reels_capabilities.api_system_manifest())
        self.assertEqual(sys_data["version"], reels_capabilities.STUDIO_VERSION)
        self.assertEqual(sys_data["editor_attribution"]["header_fallback"], "X-Reel-Editor")


if __name__ == "__main__":
    unittest.main()
