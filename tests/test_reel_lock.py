import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import reels_mcp
import reels_routes


class _FakeRequest:
    def __init__(self, body=None, headers=None, query_params=None):
        self._body = body
        self.headers = headers or {}
        self.query_params = query_params or {}
        self.client = mock.Mock(host="127.0.0.1")

    async def json(self):
        return self._body

    async def body(self):
        return json.dumps(self._body or {}).encode("utf-8")


def _resp_status(res):
    return res.status_code if hasattr(res, "status_code") else 200


def _resp_json(res):
    if hasattr(res, "body"):
        return json.loads(res.body.decode("utf-8"))
    return res


class ReelLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reels_dir = os.path.join(self.tmp.name, "reels")
        self.viedit_dir = os.path.join(self.tmp.name, "viedit_projects")
        os.makedirs(self.reels_dir, exist_ok=True)
        os.makedirs(self.viedit_dir, exist_ok=True)

        self.patchers = [
            mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir),
            mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir),
        ]
        for p in self.patchers:
            p.start()

        # Draft reel (unlocked by default)
        self.draft_slug = "draft-reel"
        os.makedirs(os.path.join(self.reels_dir, self.draft_slug), exist_ok=True)
        with open(os.path.join(self.reels_dir, self.draft_slug, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"reel_id": self.draft_slug, "status": "draft", "title": "Draft"}, f)

        # Rendered reel (locked by default)
        self.rendered_slug = "rendered-reel"
        rdir = os.path.join(self.reels_dir, self.rendered_slug)
        pdir = os.path.join(self.viedit_dir, self.rendered_slug)
        os.makedirs(rdir, exist_ok=True)
        os.makedirs(os.path.join(pdir, "work", "brolls"), exist_ok=True)
        with open(os.path.join(rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"reel_id": self.rendered_slug, "status": "rendered", "title": "Rendered"}, f)
        with open(os.path.join(rdir, "final.mp4"), "wb") as f:
            f.write(b"MP4")
        with open(os.path.join(pdir, "work", "brolls", "clip.mp4"), "wb") as f:
            f.write(b"CLIP")

    def tearDown(self):
        for p in self.patchers:
            p.stop()
        self.tmp.cleanup()

    def test_default_lock_states_exposed_read_only(self):
        d_draft = asyncio.run(reels_routes.api_get_reel(self.draft_slug))
        self.assertFalse(d_draft["locked"])

        d_rend = asyncio.run(reels_routes.api_get_reel(self.rendered_slug))
        self.assertTrue(d_rend["locked"])

        d_list = asyncio.run(reels_routes.api_list_reels())
        by_id = {x["reel_id"]: x for x in d_list["reels"]}
        self.assertFalse(by_id[self.draft_slug]["locked"])
        self.assertTrue(by_id[self.rendered_slug]["locked"])

    def test_no_mcp_tool_can_change_lock(self):
        tool_names = [t["name"] for t in reels_mcp.MCP_TOOLS_SPEC]
        self.assertFalse(any("lock" in n for n in tool_names))

    def test_locked_reel_blocks_api_mutations_and_put_cannot_unlock(self):
        # PUT cannot change locked field
        r_put_unlock = asyncio.run(
            reels_routes.api_update_reel(self.rendered_slug, _FakeRequest({"locked": False}))
        )
        self.assertEqual(_resp_status(r_put_unlock), 403)

        # PUT cannot edit title while locked
        r_put = asyncio.run(
            reels_routes.api_update_reel(self.rendered_slug, _FakeRequest({"title": "Hacked"}))
        )
        self.assertEqual(_resp_status(r_put), 423)
        self.assertEqual(_resp_json(r_put)["code"], "REEL_LOCKED")

        # Other mutating endpoints return 423
        self.assertEqual(
            _resp_status(asyncio.run(reels_routes.api_upload_edit_plan(self.rendered_slug, _FakeRequest({"scenes": []})))),
            423,
        )
        self.assertEqual(
            _resp_status(asyncio.run(reels_routes.api_render_reel(self.rendered_slug, _FakeRequest({})))),
            423,
        )
        self.assertEqual(
            _resp_status(asyncio.run(reels_routes.api_auto_plan(self.rendered_slug, _FakeRequest({})))),
            423,
        )
        self.assertEqual(
            _resp_status(asyncio.run(reels_routes.api_reset_reel(self.rendered_slug, _FakeRequest({"confirm": True})))),
            423,
        )
        self.assertEqual(
            _resp_status(asyncio.run(reels_routes.api_delete_reel_broll(self.rendered_slug, "clip.mp4"))),
            423,
        )
        self.assertEqual(
            _resp_status(asyncio.run(reels_routes.api_delete_reel(self.rendered_slug))),
            423,
        )

    def test_locked_reel_blocks_mcp_mutations(self):
        res_plan = asyncio.run(
            reels_mcp._mcp_handle_message({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "upload_edit_plan",
                    "arguments": {"reel_id": self.rendered_slug, "plan": {"scenes": []}},
                },
            })
        )
        self.assertTrue(res_plan["result"]["isError"])
        self.assertIn("locked", res_plan["result"]["content"][0]["text"].lower())

        res_create = asyncio.run(
            reels_mcp._mcp_handle_message({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "create_reel",
                    "arguments": {"reel_id": self.rendered_slug, "title": "Overwrite", "force": True},
                },
            })
        )
        self.assertTrue(res_create["result"]["isError"])
        self.assertIn("locked", res_create["result"]["content"][0]["text"].lower())

        # Read-only MCP get_reel still succeeds and reports locked=true
        res_get = asyncio.run(
            reels_mcp._mcp_handle_message({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_reel", "arguments": {"reel_id": self.rendered_slug}},
            })
        )
        self.assertFalse(res_get["result"].get("isError", False))
        payload = json.loads(res_get["result"]["content"][0]["text"])
        self.assertTrue(payload["locked"])

    def test_web_ui_lock_endpoint_toggles_and_allows_edits_when_unlocked(self):
        # Missing X-Reels-UI header is rejected
        r_no_hdr = asyncio.run(
            reels_routes.api_toggle_reel_lock(self.rendered_slug, _FakeRequest({"locked": False}))
        )
        self.assertEqual(_resp_status(r_no_hdr), 403)

        # Unlock via Web UI header
        r_unlock = asyncio.run(
            reels_routes.api_toggle_reel_lock(
                self.rendered_slug,
                _FakeRequest({"locked": False}, headers={"X-Reels-UI": "1"}),
            )
        )
        self.assertEqual(_resp_status(r_unlock), 200)
        self.assertFalse(r_unlock["locked"])

        # Now editing succeeds
        r_put = asyncio.run(
            reels_routes.api_update_reel(self.rendered_slug, _FakeRequest({"title": "Updated Title"}))
        )
        self.assertEqual(_resp_status(r_put), 200)
        self.assertEqual(r_put["title"], "Updated Title")
        self.assertFalse(r_put["locked"])

        # Re-lock via Web UI header
        r_relock = asyncio.run(
            reels_routes.api_toggle_reel_lock(
                self.rendered_slug,
                _FakeRequest({"locked": True}, headers={"X-Reels-UI": "1"}),
            )
        )
        self.assertEqual(_resp_status(r_relock), 200)
        self.assertTrue(r_relock["locked"])
        r_blocked = asyncio.run(
            reels_routes.api_update_reel(self.rendered_slug, _FakeRequest({"title": "Blocked Again"}))
        )
        self.assertEqual(_resp_status(r_blocked), 423)


if __name__ == "__main__":
    unittest.main()
