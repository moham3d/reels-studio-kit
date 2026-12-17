import json
import os
import tempfile
import unittest
from unittest import mock

import reels_routes


class PublishCleanupAndWorkResetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reels_dir = os.path.join(self.tmp.name, "reels")
        self.viedit_dir = os.path.join(self.tmp.name, "viedit_projects")
        os.makedirs(self.reels_dir, exist_ok=True)
        os.makedirs(self.viedit_dir, exist_ok=True)

        self.slug = "test-cleanup-reel"
        self.rdir = os.path.join(self.reels_dir, self.slug)
        self.pdir = os.path.join(self.viedit_dir, self.slug)
        os.makedirs(os.path.join(self.rdir, ".trash", "old_reset"), exist_ok=True)
        os.makedirs(os.path.join(self.rdir, "scenes"), exist_ok=True)
        os.makedirs(os.path.join(self.pdir, "work", "brolls"), exist_ok=True)
        os.makedirs(os.path.join(self.pdir, "work", "overlays"), exist_ok=True)
        os.makedirs(os.path.join(self.pdir, "output"), exist_ok=True)

        # Populate reel files
        with open(os.path.join(self.rdir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump({"reel_id": self.slug, "status": "rendered", "title": "Test"}, f)
        for name, data in [
            ("final.mp4", b"FINAL_MP4_BYTES"),
            ("vo.wav", b"VO_WAV_BYTES"),
            ("script.txt", b"hello script"),
            ("cover.jpg", b"COVER_JPG"),
            ("cover_prompt.txt", b"prompt"),
            ("motion_plan.json", b'{"style":"evidence-board","beats":[]}'),
            ("review.json", b"{}"),
        ]:
            with open(os.path.join(self.rdir, name), "wb") as f:
                f.write(data)
        with open(os.path.join(self.rdir, "scenes", "scene_01.jpg"), "wb") as f:
            f.write(b"SCENE_01")
        with open(os.path.join(self.rdir, ".trash", "old_reset", "junk.bin"), "wb") as f:
            f.write(b"JUNK")

        # Populate viedit work files
        for rel, data in [
            ("work/edit_plan.json", b'{"totalDuration": 10}'),
            ("work/asr.json", b'{"segments": []}'),
            ("work/brolls/scene_01.jpg", b"BROLL1"),
            ("work/brolls/vo.wav", b"OLD_VO"),
            ("work/overlays/hook_god_rays.mov", b"BIG_OVERLAY_MOV"),
            ("output/temp.mp4", b"TEMP_OUT"),
        ]:
            with open(os.path.join(self.pdir, rel), "wb") as f:
                f.write(data)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cleanup_published_reel_keeps_final_vo_script_cover_motion_plan_and_tombstone(self):
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir), \
             mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir):
            res = reels_routes._cleanup_published_reel_disk_sync(self.slug)

        self.assertTrue(res["removed_viedit_dir"])
        self.assertFalse(os.path.exists(self.pdir))
        remaining = sorted(os.listdir(self.rdir))
        self.assertEqual(
            remaining,
            ["cleanup.json", "cover.jpg", "cover_prompt.txt", "final.mp4", "metadata.json", "motion_plan.json", "script.txt", "vo.wav"],
        )
        self.assertGreater(res["freed_bytes"], 0)
        with open(os.path.join(self.rdir, "cleanup.json"), "r", encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertTrue(manifest["removed_viedit_dir"])
        self.assertIn("scenes", manifest["removed_reel_entries"])

    def test_work_reset_vo_only_removes_all_work_and_keeps_only_vo_wav(self):
        # Unlock reel before resetting work folder
        with open(os.path.join(self.rdir, "metadata.json"), "r+", encoding="utf-8") as f:
            m = json.load(f)
            m["locked"] = False
            f.seek(0)
            json.dump(m, f)
            f.truncate()
        with mock.patch.object(reels_routes, "REELS_BASE", self.reels_dir), \
             mock.patch.object(reels_routes, "VIEDIT_PROJECTS_DIR", self.viedit_dir), \
             mock.patch.object(reels_routes.job_queue.queue, "cancel_for_reel", return_value=[]):
            res = reels_routes._execute_work_reset_vo_only_sync(self.slug)

        self.assertEqual(res["mode"], "work_vo_only")
        self.assertTrue(res["vo_sync"]["synced"])
        self.assertFalse(os.path.exists(os.path.join(self.pdir, "output")))
        self.assertFalse(os.path.exists(os.path.join(self.pdir, "work", "edit_plan.json")))
        self.assertFalse(os.path.exists(os.path.join(self.pdir, "work", "overlays")))
        self.assertFalse(os.path.exists(os.path.join(self.rdir, "final.mp4")))
        self.assertFalse(os.path.exists(os.path.join(self.rdir, "review.json")))

        # Only vo.wav should exist inside work/brolls/
        brolls_files = sorted(os.listdir(os.path.join(self.pdir, "work", "brolls")))
        self.assertEqual(brolls_files, ["vo.wav"])
        with open(os.path.join(self.pdir, "work", "brolls", "vo.wav"), "rb") as f:
            self.assertEqual(f.read(), b"VO_WAV_BYTES")

        # Reel metadata render_job reset to idle
        with open(os.path.join(self.rdir, "metadata.json"), "r", encoding="utf-8") as f:
            meta = json.load(f)
        self.assertEqual(meta["render_job"]["status"], "idle")
        self.assertEqual(meta["status"], "ready")


if __name__ == "__main__":
    unittest.main()
