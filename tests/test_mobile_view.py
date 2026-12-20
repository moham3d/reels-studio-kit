"""Static checks enforcing mobile viewport, touch targets, and responsive UI rules."""
import glob
import os
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT_DIR, *parts), encoding="utf-8") as fh:
        return fh.read()


class MobileViewTests(unittest.TestCase):
    def test_all_templates_have_viewport_fit_cover(self):
        pages = sorted(glob.glob(os.path.join(ROOT_DIR, "templates", "*.html")))
        self.assertGreaterEqual(len(pages), 9)
        for path in pages:
            name = os.path.basename(path)
            with open(path, encoding="utf-8") as fh:
                html = fh.read()
            self.assertIn(
                'content="width=device-width, initial-scale=1, viewport-fit=cover"',
                html,
                f"Missing viewport-fit=cover in {name}",
            )

    def test_app_css_prevents_overflow_and_enforces_touch_controls(self):
        css = read("templates", "ui", "app.css")
        self.assertIn("overflow-x: clip;", css)
        self.assertIn("touch-action: manipulation;", css)
        self.assertIn("env(safe-area-inset-top)", css)
        self.assertIn("env(safe-area-inset-bottom)", css)
        self.assertIn("font-size: 16px;", css)
        self.assertIn("min-height: 44px;", css)
        self.assertIn("min-width: 38px; min-height: 36px;", css)
        self.assertIn("width: 42px; height: 42px;", css)
        self.assertIn("max-height: calc(100dvh - 24px);", css)

    def test_studio_css_enforces_mobile_control_room_and_daw_editing(self):
        css = read("templates", "ui", "studio.css")
        self.assertIn("scroll-snap-type: x proximity;", css)
        self.assertIn(".cr-tabs {", css)
        self.assertIn(".cr-tab { flex: 0 0 auto; white-space: nowrap; min-height: 40px; }", css)
        self.assertIn(".cr-daw-body {\n    grid-template-columns: 76px minmax(0, 1fr);\n  }", css)
        self.assertIn("@media (max-width: 860px), (hover: none)", css)
        self.assertIn("width: 18px;", css)
        self.assertIn("width: 20px;\n    height: 20px;", css)
        self.assertIn("env(safe-area-inset-bottom)", css)
        self.assertIn(".font-grid { grid-template-columns: 1fr; }", css)
        self.assertIn(".dash-editor { grid-template-columns: 1fr;", css)

    def test_control_room_css_mirrors_mobile_breakpoints(self):
        css = read("templates", "ui", "control-room.css")
        self.assertIn("scroll-snap-type: x proximity;", css)
        self.assertIn(".cr-tab { flex: 0 0 auto; white-space: nowrap; min-height: 40px; }", css)
        self.assertIn(".cr-bar .cr-btn { flex: 1 1 auto; min-height: 40px;", css)

    def test_queue_and_libraries_use_cards_instead_of_tables(self):
        queue_html = read("templates", "queue.html")
        self.assertIn("class=\"q-cards\"", queue_html)
        self.assertIn("class=\"q-card ", queue_html)
        self.assertNotIn("class=\"q-table\"", queue_html)

        lib_html = read("templates", "libraries.html")
        self.assertIn('class="lib-media-grid" id="bgmBody"', lib_html)
        self.assertIn('class="lib-media-grid" id="sfxBody"', lib_html)
        self.assertIn("lib-audio-card", lib_html)
        self.assertIn("bgmEditorCard", lib_html)
        self.assertNotIn('class="lib-table"', lib_html)


if __name__ == "__main__":
    unittest.main()
