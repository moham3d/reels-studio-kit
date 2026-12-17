import os
import shutil
import subprocess
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), "r", encoding="utf-8") as fh:
        return fh.read()


class InteractiveAudioStudioTests(unittest.TestCase):
    def test_control_room_js_syntax(self):
        node = shutil.which("node") or "/home/mohamed/.local/bin/node"
        if not os.path.isfile(node):
            self.skipTest("node not installed")
        res = subprocess.run(
            [node, "--check", os.path.join(ROOT, "templates", "ui", "control-room.js")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_interactive_audio_studio_features_present(self):
        js = read("templates", "ui", "control-room.js")
        required_tokens = (
            "AudioEngine",
            "linearRampToValueAtTime",
            "drawVoWaveform",
            "buildAudioStudio",
            "buildClipInspector",
            "startClipDrag",
            '"trim-l"',
            '"trim-r"',
            '"fade-in"',
            '"fade-out"',
            '"vol"',
            "updateClipSvg",
            "splitSegmentAtPlayhead",
            "pushAudioUndo",
            "snapTime",
            "/reels/api/sfx",
            "cr-sfx-clip",
            "addNewSfx",
            "cr-daw-playhead",
            "saveSegments",
        )
        for token in required_tokens:
            self.assertIn(token, js, f"Missing expected token in control-room.js: {token}")

    def test_interactive_audio_studio_styles_present(self):
        css = read("templates", "ui", "studio.css")
        required_selectors = (
            ".cr-daw",
            ".cr-daw-toolbar",
            ".cr-daw-playhead",
            ".cr-clip",
            ".cr-clip__trim",
            ".cr-clip__fade",
            ".cr-clip__vol",
            ".cr-sfx-clip",
            ".cr-inspector",
            ".cr-daw-tooltip",
        )
        for sel in required_selectors:
            self.assertIn(sel, css, f"Missing expected CSS selector in studio.css: {sel}")


if __name__ == "__main__":
    unittest.main()
