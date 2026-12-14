"""Unit tests for Phase 2 GPU queue lane, VRAM lock serialization, and gpu_preprocess."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest

import gpu_preprocess
import job_queue


class GpuLaneTests(unittest.TestCase):
    def test_gpu_lane_fifo_and_serialization(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                q = job_queue.DualLaneQueue(persist_path=os.path.join(tmp, "queue.json"))
                events: list[str] = []

                async def make_runner(tag: str):
                    async def _runner(_job):
                        events.append(f"start:{tag}")
                        await asyncio.sleep(0.05)
                        events.append(f"end:{tag}")
                        return f"done:{tag}"
                    return _runner

                j1 = q.enqueue("gpu", "gpu_parallax:s1", "demo", "s1", await make_runner("s1"))
                j2 = q.enqueue("gpu", "gpu_parallax:s2", "demo", "s2", await make_runner("s2"))
                r1 = await q.wait_for(j1["job"]["id"], timeout=5.0)
                r2 = await q.wait_for(j2["job"]["id"], timeout=5.0)

                self.assertEqual(r1["status"], "done")
                self.assertEqual(r2["status"], "done")
                self.assertEqual(events, ["start:s1", "end:s1", "start:s2", "end:s2"])

        asyncio.run(_run())

    def test_gpu_vram_lock_mutual_exclusion(self) -> None:
        async def _run() -> None:
            active = 0
            peak = 0

            async def worker():
                nonlocal active, peak
                async with job_queue.acquire_gpu_vram_lock():
                    active += 1
                    peak = max(peak, active)
                    await asyncio.sleep(0.05)
                    active -= 1

            await asyncio.gather(worker(), worker(), worker())
            self.assertEqual(peak, 1)

        asyncio.run(_run())

    def test_gpu_capabilities_probe(self) -> None:
        caps = gpu_preprocess.get_gpu_capabilities()
        self.assertIn("workers", caps)
        for name in ("depth", "cutout", "lama", "parallax", "rife"):
            self.assertTrue(caps["workers"][name], f"Missing worker: {name}")


if __name__ == "__main__":
    unittest.main()
