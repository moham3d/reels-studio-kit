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

    def test_asr_under_gpu_vram_lock_does_not_deadlock(self) -> None:
        """Regression test: holding acquire_gpu_vram_lock() and running
        caption_asr.transcribe_local_whisper(..., use_vram_lock=False) in a worker
        thread must complete without deadlocking on gpu_vram_lock."""
        import json
        import sys
        import wave
        from unittest import mock

        import caption_asr

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                wav_path = os.path.join(tmp, "vo.wav")
                with wave.open(wav_path, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(b"\x00\x00" * 1600)

                fake_model = os.path.join(tmp, "fake.gguf")
                with open(fake_model, "wb") as f:
                    f.write(b"fake")

                fake_out = json.dumps({
                    "engine": "transcribe_cpp",
                    "model": fake_model,
                    "backend": "cuda",
                    "language": "ar",
                    "duration_sec": 0.1,
                    "text": "مرحبا",
                    "segments": [{"index": 0, "start": 0.0, "end": 0.1, "t0_ms": 0, "t1_ms": 100, "text": "مرحبا"}],
                }).encode("utf-8")

                class _FakeProc:
                    pid = 999999
                    returncode = 0

                    def communicate(self, input=None, timeout=None):
                        return fake_out, b""

                    def poll(self):
                        return 0

                real_popen = caption_asr.subprocess.Popen

                def _selective_popen(cmd, *args, **kwargs):
                    if cmd and cmd[0] == sys.executable:
                        return _FakeProc()
                    return real_popen(cmd, *args, **kwargs)

                with mock.patch("caption_asr.subprocess.Popen", side_effect=_selective_popen):
                    async with job_queue.acquire_gpu_vram_lock():
                        res = await asyncio.wait_for(
                            asyncio.to_thread(
                                caption_asr.transcribe_local_whisper,
                                wav_path,
                                model_path=fake_model,
                                python_bin=sys.executable,
                                use_vram_lock=False,
                                job_id="test-asr-job",
                            ),
                            timeout=5.0,
                        )
                self.assertEqual(res["text"], "مرحبا")
                self.assertFalse(job_queue.gpu_vram_lock.locked())

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
