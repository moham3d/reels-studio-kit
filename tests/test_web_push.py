"""Tests for Web Push notifications (VAPID, subscriptions, hooks, routes)."""
import asyncio
import json
import os
import stat
import tempfile
import unittest
from unittest.mock import MagicMock


class FakeWebPushException(Exception):
    def __init__(self, status_code: int, message: str = "push error"):
        super().__init__(message)
        self.response = MagicMock(status_code=status_code)


class WebPushManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config_path = os.path.join(self.tmp.name, "push_config.json")
        self.subs_path = os.path.join(self.tmp.name, "push_subscriptions.json")

    def tearDown(self):
        self.tmp.cleanup()

    def _valid_sub(self, suffix="1"):
        return {
            "endpoint": f"https://fcm.googleapis.com/fcm/send/device-{suffix}",
            "keys": {
                "p256dh": "BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U",
                "auth": "tBHItJI5svbpez7KI4CCXg",
            },
        }

    def test_vapid_keys_generated_and_persisted_with_0600(self):
        import web_push

        mgr = web_push.WebPushManager(
            config_path=self.config_path,
            subs_path=self.subs_path,
            sender=MagicMock(),
        )
        status = mgr.get_status()
        self.assertTrue(status["enabled"])
        self.assertTrue(len(status["vapid_public_key"]) >= 80)
        self.assertEqual(status["subscription_count"], 0)
        self.assertTrue(status["events"]["job_queued"])
        self.assertTrue(status["events"]["reel_created"])
        self.assertFalse(status["events"]["job_finished"])
        self.assertFalse(status["events"]["job_failed"])

        mode = stat.S_IMODE(os.stat(self.config_path).st_mode)
        self.assertEqual(mode, 0o600)

        # Reloading reuses the same VAPID public key
        mgr2 = web_push.WebPushManager(
            config_path=self.config_path,
            subs_path=self.subs_path,
            sender=MagicMock(),
        )
        self.assertEqual(mgr2.get_status()["vapid_public_key"], status["vapid_public_key"])

    def test_subscribe_validation_rejects_malformed(self):
        import web_push

        mgr = web_push.WebPushManager(
            config_path=self.config_path,
            subs_path=self.subs_path,
            sender=MagicMock(),
        )
        for bad in (
            {},
            {"endpoint": ""},
            {"endpoint": "ftp://invalid", "keys": {"p256dh": "a", "auth": "b"}},
            {"endpoint": "https://push.example/1", "keys": {"p256dh": "a"}},
            {"endpoint": "https://push.example/1", "keys": {"auth": "b"}},
        ):
            with self.assertRaises(ValueError):
                mgr.subscribe(bad)
        self.assertEqual(mgr.get_status()["subscription_count"], 0)

    def test_subscribe_unsubscribe_and_0600(self):
        import web_push

        mgr = web_push.WebPushManager(
            config_path=self.config_path,
            subs_path=self.subs_path,
            sender=MagicMock(),
        )
        sub1 = self._valid_sub("a")
        res = mgr.subscribe(sub1, user_agent="Chrome/130")
        self.assertEqual(res["subscription_count"], 1)
        self.assertEqual(stat.S_IMODE(os.stat(self.subs_path).st_mode), 0o600)

        # Duplicate endpoint updates in place rather than duplicating
        res2 = mgr.subscribe(sub1, user_agent="Chrome/131")
        self.assertEqual(res2["subscription_count"], 1)

        res3 = mgr.unsubscribe(sub1["endpoint"])
        self.assertEqual(res3["subscription_count"], 0)
        self.assertTrue(res3["removed"])

    def test_event_filtering_and_410_pruning(self):
        import web_push

        sent_calls = []

        def fake_sender(subscription_info, data, vapid_private_key, vapid_claims, timeout=10):
            ep = subscription_info["endpoint"]
            if ep.endswith("stale"):
                raise FakeWebPushException(410, "Gone")
            sent_calls.append((ep, json.loads(data)))

        mgr = web_push.WebPushManager(
            config_path=self.config_path,
            subs_path=self.subs_path,
            sender=fake_sender,
        )
        mgr.subscribe(self._valid_sub("ok"))
        mgr.subscribe(self._valid_sub("stale"))

        # Disabled event should not invoke sender
        summary = mgr.dispatch_sync("job_finished", "Done", "Body", "/reels/queue")
        self.assertEqual(summary["sent"], 0)
        self.assertEqual(len(sent_calls), 0)

        # Enabled event sends to valid and prunes 410 stale
        summary2 = mgr.dispatch_sync("job_queued", "Render queued", "My reel", "/reels/my-reel", tag="job-1")
        self.assertEqual(summary2["sent"], 1)
        self.assertEqual(summary2["pruned"], 1)
        self.assertEqual(mgr.get_status()["subscription_count"], 1)
        self.assertEqual(sent_calls[0][1]["title"], "Render queued")
        self.assertEqual(sent_calls[0][1]["url"], "/reels/my-reel")

    def test_update_events_persists(self):
        import web_push

        mgr = web_push.WebPushManager(
            config_path=self.config_path,
            subs_path=self.subs_path,
            sender=MagicMock(),
        )
        updated = mgr.update_events({"job_finished": True, "job_failed": True, "unknown_key": True})
        self.assertTrue(updated["job_finished"])
        self.assertTrue(updated["job_failed"])
        self.assertNotIn("unknown_key", updated)


class QueuePushHookTests(unittest.TestCase):
    def test_queue_fires_only_on_non_deduplicated_enqueue(self):
        import job_queue

        with tempfile.TemporaryDirectory() as tmp:
            q = job_queue.DualLaneQueue(persist_path=os.path.join(tmp, "q.json"))
            events = []
            q.add_listener(lambda ev, job: events.append((ev, job["id"], job["reel_id"])))

            async def run_case():
                gate = asyncio.Event()

                async def runner(job):
                    await gate.wait()
                    return "ok"

                r1 = q.enqueue("render", "render", "demo-reel", "Demo Reel", runner)
                r2 = q.enqueue("render", "render", "demo-reel", "Demo Reel", runner)
                self.assertFalse(r1["deduplicated"])
                self.assertTrue(r2["deduplicated"])
                gate.set()
                await q.wait_for(r1["job"]["id"], timeout=5.0)

            asyncio.run(run_case())
            queued_events = [e for e in events if e[0] == "job_queued"]
            finished_events = [e for e in events if e[0] == "job_finished"]
            self.assertEqual(len(queued_events), 1)
            self.assertEqual(queued_events[0][2], "demo-reel")
            self.assertEqual(len(finished_events), 1)


class PushRoutesAndHooksTests(unittest.TestCase):
    def test_sw_manifest_and_page_injection(self):
        import reels_routes as R

        sw_resp = asyncio.run(R.api_serve_service_worker())
        self.assertEqual(sw_resp.status_code, 200)
        self.assertIn("javascript", sw_resp.media_type)
        self.assertEqual(sw_resp.headers.get("service-worker-allowed"), "/")
        self.assertEqual(sw_resp.headers.get("cache-control"), "no-cache")

        man_resp = asyncio.run(R.api_serve_webmanifest())
        self.assertEqual(man_resp.status_code, 200)
        man = json.loads(man_resp.body.decode("utf-8"))
        self.assertEqual(man["start_url"], "/reels")
        self.assertEqual(man["display"], "standalone")

        page = R._render_page("dashboard.html")
        self.assertIn('rel="manifest" href="/reels/manifest.webmanifest"', page.body.decode("utf-8"))

    def test_mcp_create_reel_notifies_only_when_new(self):
        import reels_mcp
        import reels_routes as R
        import web_push

        orig_base = R.REELS_BASE
        orig_notify = web_push.notify_reel_created
        calls = []

        try:
            with tempfile.TemporaryDirectory() as tmp:
                R.REELS_BASE = tmp
                web_push.notify_reel_created = lambda *a, **kw: calls.append((a, kw))

                res1 = reels_mcp._mcp_create_reel(
                    {"reel_id": "push-test-reel", "editor": "codex", "channel_id": "taaraf", "title": "First"}
                )
                self.assertEqual(res1["status"], "ok")
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][0][0], "push-test-reel")

                # Updating existing reel must NOT notify again
                res2 = reels_mcp._mcp_create_reel(
                    {"reel_id": "push-test-reel", "editor": "codex", "channel_id": "taaraf", "title": "Updated"}
                )
                self.assertEqual(res2["status"], "ok")
                self.assertEqual(len(calls), 1)
        finally:
            R.REELS_BASE = orig_base
            web_push.notify_reel_created = orig_notify


if __name__ == "__main__":
    unittest.main()
