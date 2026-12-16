"""Static checks for the Studio UI redesign surfaces.

Text-only assertions: these tests read templates/routes as files and never
import server modules, so they stay fast and side-effect free.
"""
import os
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT_DIR, *parts), encoding="utf-8") as fh:
        return fh.read()


class StudioUiRedesignTests(unittest.TestCase):
    def test_new_pages_exist_with_shell(self):
        for name in ("dashboard.html", "queue.html", "libraries.html"):
            page = read("templates", name)
            self.assertIn("<!-- @shell -->", page, name)
            self.assertIn("/reels/ui/app.js", page, name)

    def test_routes_registered_before_reel_detail(self):
        routes = read("reels_routes.py")
        detail = routes.index('@router.get("/reels/{reel_id}"')
        for path in ("/reels/dashboard", "/reels/queue", "/reels/libraries"):
            self.assertLess(routes.index(f'@router.get("{path}"'), detail, path)

    def test_rail_links_new_pages(self):
        shell = read("templates", "ui", "shell.html")
        for href in ("/reels/dashboard", "/reels/queue", "/reels/libraries"):
            self.assertIn(f'href="{href}"', shell)

    def test_control_room_assets_wired_into_detail(self):
        detail = read("templates", "reel_detail.html")
        self.assertIn("/reels/ui/control-room.css", detail)
        self.assertIn("/reels/ui/control-room.js", detail)

    def test_no_bulk_publish_surface(self):
        for name in ("dashboard.html", "queue.html", "libraries.html"):
            self.assertNotIn("publish/all", read("templates", name), name)
        self.assertNotIn("publish/all", read("templates", "ui", "control-room.js"))

    def test_gate_and_lock_language_present(self):
        js = read("templates", "ui", "control-room.js")
        for token in ("Draft", "Previewed", "Reviewed", "Rendered", "Published", "locked"):
            self.assertIn(token, js)


if __name__ == "__main__":
    unittest.main()
