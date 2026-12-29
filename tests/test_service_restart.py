"""Tests for master-key-only reels-studio.service restart endpoint and boot identity."""
import asyncio
import json
import os
import types
import unittest
from unittest.mock import patch

os.environ.setdefault("REELS_API_KEY", "test-master-key-for-restart-1234567890")

import agent_tasks
import channels
import job_queue
import reels_routes
import server


class _FakeRequest:
    def __init__(
        self,
        path="/reels/api/service/restart",
        method="POST",
        headers=None,
        body=None,
        raw_body_error=False,
        agent_role=None,
        scoped_channel_id=None,
        cookies=None,
    ):
        self.url = types.SimpleNamespace(path=path)
        self.method = method
        self.headers = headers or {}
        self.cookies = cookies or {}
        self.client = types.SimpleNamespace(host="127.0.0.1")
        self.state = types.SimpleNamespace(
            agent_role=agent_role,
            scoped_channel_id=scoped_channel_id,
        )
        self._body = body
        self._raw_body_error = raw_body_error

    async def json(self):
        if self._raw_body_error:
            raise ValueError("invalid json")
        if self._body is None:
            return {}
        return self._body


class ServiceRestartTests(unittest.TestCase):
    def setUp(self):
        self.scheduled = []
        self._orig_scheduled_flag = getattr(reels_routes, "_restart_scheduled", False)
        self._orig_scheduler = getattr(reels_routes, "_schedule_self_sigterm", None)
        reels_routes._restart_scheduled = False
        reels_routes._schedule_self_sigterm = lambda delay_seconds=0.5: self.scheduled.append(delay_seconds)

    def tearDown(self):
        reels_routes._restart_scheduled = self._orig_scheduled_flag
        if self._orig_scheduler is not None:
            reels_routes._schedule_self_sigterm = self._orig_scheduler

    def _run_middleware(self, req):
        called = []

        async def call_next(r):
            called.append(True)
            return types.SimpleNamespace(status_code=200, body=b'{"ok":true}')

        resp = asyncio.run(server.auth_middleware(req, call_next))
        return resp, bool(called)

    def test_health_includes_boot_id_and_started_at(self):
        body = asyncio.run(server.health())
        self.assertEqual(body.get("boot_id"), server.BOOT_ID)
        self.assertEqual(body.get("started_at"), server.STARTED_AT)
        self.assertTrue(isinstance(body["boot_id"], str) and len(body["boot_id"]) > 0)
        self.assertTrue(isinstance(body["started_at"], str) and "T" in body["started_at"])

    def test_restart_requires_auth(self):
        req = _FakeRequest(path="/reels/api/service/restart", method="POST")
        resp, passed = self._run_middleware(req)
        self.assertFalse(passed)
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(self.scheduled, [])

    def test_restart_rejects_channel_scoped_key(self):
        import api_keys

        req = _FakeRequest(
            path="/reels/api/service/restart",
            method="POST",
            headers={"Authorization": "Bearer rsk_ch2_secretkey"},
        )
        with patch.object(
            api_keys,
            "resolve_key",
            return_value={
                "key_id": "rk_ch2",
                "name": "ch2",
                "channels": ["ch2"],
                "scopes": ["reels:read", "channels:read"],
                "is_master": False,
            },
        ):
            resp, passed = self._run_middleware(req)
        self.assertFalse(passed)
        self.assertEqual(resp.status_code, 403)
        payload = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(payload.get("error_code"), "OWNER_KEY_REQUIRED")
        self.assertEqual(self.scheduled, [])

    def test_restart_rejects_agent_scoped_key(self):
        import api_keys

        req = _FakeRequest(
            path="/reels/api/service/restart",
            method="POST",
            headers={"Authorization": "Bearer rsk_muse_secretkey"},
        )
        with patch.object(
            api_keys,
            "resolve_key",
            return_value={
                "key_id": "rk_muse",
                "name": "muse",
                "channels": ["*"],
                "scopes": ["agent:tasks", "agent:chat"],
                "is_master": False,
            },
        ):
            resp, passed = self._run_middleware(req)
        self.assertFalse(passed)
        self.assertEqual(resp.status_code, 403)
        payload = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(payload.get("error_code"), "OWNER_KEY_REQUIRED")
        self.assertEqual(self.scheduled, [])

    def test_restart_allows_master_key_through_middleware(self):
        req = _FakeRequest(
            path="/reels/api/service/restart",
            method="POST",
            headers={"Authorization": f"Bearer {server.API_KEY}"},
        )
        resp, passed = self._run_middleware(req)
        self.assertTrue(passed)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(req.state.agent_role, "mohamed")
        self.assertIsNone(req.state.scoped_channel_id)

    def test_restart_blocks_when_running_jobs_exist(self):
        snap = {
            "active_count": 3,
            "running": [
                {
                    "id": "job-1",
                    "type": "render",
                    "reel_id": "demo-reel",
                    "status": "running",
                    "message": "Rendering frame 10/100",
                }
            ],
            "queued": [{"id": "job-2"}, {"id": "job-3"}],
            "recent": [],
        }
        req = _FakeRequest(agent_role="mohamed", scoped_channel_id=None, body={})
        with patch.object(job_queue.queue, "snapshot", return_value=snap):
            resp = asyncio.run(reels_routes.api_restart_service(req))
        self.assertEqual(resp.status_code, 409)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["error_code"], "ACTIVE_JOBS")
        self.assertEqual(len(body["running_jobs"]), 1)
        self.assertEqual(body["running_jobs"][0]["id"], "job-1")
        self.assertEqual(body["queued_count"], 2)
        self.assertEqual(self.scheduled, [])

    def test_restart_force_overrides_active_jobs(self):
        snap = {
            "active_count": 1,
            "running": [
                {
                    "id": "job-1",
                    "type": "gpu",
                    "reel_id": "demo-reel",
                    "status": "running",
                    "message": "Processing",
                }
            ],
            "queued": [],
            "recent": [],
        }
        req = _FakeRequest(
            agent_role="mohamed",
            scoped_channel_id=None,
            body={"force": True},
        )
        with patch.object(job_queue.queue, "snapshot", return_value=snap):
            resp = asyncio.run(reels_routes.api_restart_service(req))
        self.assertEqual(resp.status_code, 202)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["status"], "restarting")
        self.assertEqual(body["boot_id"], server.BOOT_ID)
        self.assertEqual(body["started_at"], server.STARTED_AT)
        self.assertEqual(body["delay_seconds"], 0.5)
        self.assertEqual(self.scheduled, [0.5])

    def test_restart_handles_malformed_body_as_no_force(self):
        snap = {
            "active_count": 1,
            "running": [
                {
                    "id": "job-9",
                    "type": "publish",
                    "reel_id": "my-reel",
                    "status": "running",
                    "message": "Uploading",
                }
            ],
            "queued": [],
            "recent": [],
        }
        req = _FakeRequest(
            agent_role="mohamed",
            scoped_channel_id=None,
            raw_body_error=True,
        )
        with patch.object(job_queue.queue, "snapshot", return_value=snap):
            resp = asyncio.run(reels_routes.api_restart_service(req))
        self.assertEqual(resp.status_code, 409)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["error_code"], "ACTIVE_JOBS")
        self.assertEqual(self.scheduled, [])

    def test_restart_rejects_duplicate_in_progress(self):
        snap = {"active_count": 0, "running": [], "queued": [], "recent": []}
        req1 = _FakeRequest(agent_role="mohamed", scoped_channel_id=None, body={})
        req2 = _FakeRequest(agent_role="mohamed", scoped_channel_id=None, body={})
        with patch.object(job_queue.queue, "snapshot", return_value=snap):
            first = asyncio.run(reels_routes.api_restart_service(req1))
            second = asyncio.run(reels_routes.api_restart_service(req2))
        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 409)
        body2 = json.loads(second.body.decode("utf-8"))
        self.assertEqual(body2["error_code"], "RESTART_IN_PROGRESS")
        self.assertEqual(self.scheduled, [0.5])

    def test_restart_defense_in_depth_checks_request_state(self):
        req = _FakeRequest(
            agent_role="gemini",
            scoped_channel_id="ch1",
            body={"force": True},
        )
        resp = asyncio.run(reels_routes.api_restart_service(req))
        self.assertEqual(resp.status_code, 403)
        body = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(body["error_code"], "MASTER_KEY_REQUIRED")
        self.assertEqual(self.scheduled, [])

    def test_settings_html_contains_service_control_card(self):
        settings_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "templates",
            "settings.html",
        )
        with open(settings_path, "r", encoding="utf-8") as f:
            html = f.read()
        self.assertIn('id="serviceControlCard"', html)
        self.assertIn('id="restartServiceBtn"', html)
        self.assertIn('id="serviceStatusText"', html)
        self.assertIn("/reels/api/service/restart", html)


if __name__ == "__main__":
    unittest.main()
