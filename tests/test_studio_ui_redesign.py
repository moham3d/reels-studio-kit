"""Static and route-contract checks for the Taaraf Studio UI redesign.

Covers:
- Replace-don't-append routing (/reels -> dashboard, /reels/list -> list, /videos -> 302)
- Reserved route precedence and reserved reel_id rejection
- Single-UI reel detail (Control Room default, ?legacy=1 opt-in)
- Unified studio.css with no per-page inline <style> blocks
- Rail navigation links and no bulk-publish surface
"""
import os
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT_DIR, *parts), encoding="utf-8") as fh:
        return fh.read()


class StudioUiRedesignTests(unittest.TestCase):
    def test_pages_exist_with_shell_and_unified_css(self):
        for name in ("dashboard.html", "queue.html", "libraries.html", "agents.html", "reels.html", "reel_detail.html", "not_found.html"):
            page = read("templates", name)
            self.assertIn("<!-- @shell -->", page, name)
            self.assertRegex(page, r"/reels/ui/app\.js\?v=\d{4}-\d{2}-\d{2}-\d+", name)
            self.assertRegex(page, r"/reels/ui/studio\.css\?v=\d{4}-\d{2}-\d{2}-\d+", name)
            self.assertNotIn("<style>", page, f"inline <style> should be moved to studio.css: {name}")

    def test_routes_registered_before_reel_detail(self):
        routes = read("reels_routes.py")
        detail = routes.index('@router.get("/reels/{reel_id}"')
        for path in ("/reels", "/reels/dashboard", "/reels/list", "/reels/queue", "/reels/libraries", "/reels/docs", "/reels/catalog", "/reels/settings", "/reels/mcp"):
            self.assertLess(routes.index(f'@router.get("{path}"'), detail, path)

    def test_landing_and_list_routes_and_redirects(self):
        routes = read("reels_routes.py")
        self.assertIn('async def reels_dashboard_page(view: Optional[str] = None):\n', routes)
        self.assertIn('return _render_page("dashboard.html")', routes)
        self.assertIn('async def reels_list_page():\n    return _render_page("reels.html")', routes)
        self.assertIn('return RedirectResponse("/reels/list?format=long", status_code=302)', routes)
        self.assertIn('return RedirectResponse("/reels/libraries#bgm", status_code=302)', routes)
        self.assertIn('return RedirectResponse("/reels/libraries#snippets", status_code=302)', routes)
        self.assertIn('status_code=404', routes)

    def test_reserved_reel_ids_rejected(self):
        import reels_routes as R
        for reserved in ("list", "dashboard", "queue", "libraries", "catalog", "docs", "settings", "mcp", "api", "ui"):
            self.assertIn(reserved, R.RESERVED_REEL_IDS)
            with self.assertRaises(ValueError):
                R._validate_reel_id(reserved)
            with self.assertRaises(ValueError):
                R._validate_reel_id(reserved.upper())

    def test_list_page_has_correct_data_page_and_no_legacy_views(self):
        reels_html = read("templates", "reels.html")
        self.assertIn('data-page="list"', reels_html)
        for removed in ('id="templatesView"', 'id="bgmView"', 'id="fontsView"'):
            self.assertNotIn(removed, reels_html)

    def test_rail_links_new_routes(self):
        shell = read("templates", "ui", "shell.html")
        for href in ('href="/reels"', 'href="/reels/list"', 'href="/reels/list?format=long"', 'href="/reels/queue"', 'href="/reels/libraries"', 'href="/reels/agents"'):
            self.assertIn(href, shell)
        for old_href in ('href="/reels?view=templates"', 'href="/reels?view=bgm"', 'href="/reels?view=fonts"', 'href="/reels/catalog"'):
            self.assertNotIn(old_href, shell)
        for removed in ('data-action="open-queue"', 'id="queueDialog"', 'id="queueLivePill"', 'rail-queue'):
            self.assertNotIn(removed, shell)

    def test_catalog_merged_into_libraries_and_agents_enhanced(self):
        libs = read("templates", "libraries.html")
        for token in ('id="tab-snippets"', 'id="panel-snippets"', "/reels/api/catalog/categories", "/reels/api/catalog/search", 'id="recipeDialog"'):
            self.assertIn(token, libs, token)
        self.assertNotIn('href="/reels/catalog"', libs)

        agents = read("templates", "agents.html")
        for token in (
            'class="ag-workflow"',
            'data-scope="active"',
            'id="agKind"',
            'value="in_progress"',
            'id="agCreateDialog"',
            "/return",
            "/sign",
            "/thread",
            "/cancel",
        ):
            self.assertIn(token, agents, token)

    def test_control_room_replaces_detail_layout_by_default(self):
        detail = read("templates", "reel_detail.html")
        self.assertRegex(detail, r"/reels/ui/studio\.css\?v=\d{4}-\d{2}-\d{2}-\d+")
        self.assertRegex(detail, r"/reels/ui/control-room\.js\?v=\d{4}-\d{2}-\d{2}-\d+")
        self.assertNotIn("toggleLegacyBtn", detail)
        self.assertNotIn("?legacy=1", detail)
        js = read("templates", "ui", "control-room.js")
        self.assertIn("adoptLegacyPanels", js)
        self.assertNotIn('get("legacy")', js)

    def test_no_bulk_publish_surface(self):
        for name in ("dashboard.html", "queue.html", "libraries.html"):
            self.assertNotIn("publish/all", read("templates", name), name)
        self.assertNotIn("publish/all", read("templates", "ui", "control-room.js"))

    def test_gate_and_lock_language_present(self):
        js = read("templates", "ui", "control-room.js")
        for token in ("Draft", "Previewed", "Reviewed", "Rendered", "Published"):
            self.assertIn(token, js)

    def test_libraries_bgm_and_sfx_upload_and_delete(self):
        import asyncio
        import io
        import tempfile
        import wave
        from fastapi import UploadFile
        import bgm_catalog
        import reels_media_routes

        html = read("templates", "libraries.html")
        for token in (
            'id="bgmUploadBtn"',
            'id="bgmUploadInput"',
            'id="sfxUploadBtn"',
            'id="sfxUploadInput"',
            "/reels/api/bgm/upload",
            "/reels/api/sfx/upload",
            "data-bgm-delete",
            "data-sfx-delete",
        ):
            self.assertIn(token, html, token)

        orig_sfx_dir = bgm_catalog.SFX_DIR
        orig_sfx_cat = bgm_catalog.SFX_CATALOG_PATH
        orig_fp = bgm_catalog._LAST_SFX_FINGERPRINT
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bgm_catalog.SFX_DIR = os.path.join(tmp, "sfx")
                bgm_catalog.SFX_CATALOG_PATH = os.path.join(tmp, "sfx-catalog.json")
                bgm_catalog._LAST_SFX_FINGERPRINT = None

                buf = io.BytesIO()
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(22050)
                    wf.writeframes(b"\x00\x00" * 2205)
                buf.seek(0)

                up = UploadFile(filename="custom pop!.wav", file=buf)
                res = asyncio.run(reels_media_routes.api_upload_sfx(up))
                self.assertEqual(res["uploaded"], "custom-pop-.wav")
                self.assertTrue(os.path.isfile(os.path.join(bgm_catalog.SFX_DIR, "custom-pop-.wav")))

                bad = UploadFile(filename="bad.txt", file=io.BytesIO(b"nope"))
                bad_res = asyncio.run(reels_media_routes.api_upload_sfx(bad))
                self.assertEqual(bad_res.status_code, 400)

                del_res = asyncio.run(reels_media_routes.api_delete_sfx("custom-pop-.wav"))
                self.assertEqual(del_res["deleted"], "custom-pop-.wav")
                self.assertFalse(os.path.isfile(os.path.join(bgm_catalog.SFX_DIR, "custom-pop-.wav")))
        finally:
            bgm_catalog.SFX_DIR = orig_sfx_dir
            bgm_catalog.SFX_CATALOG_PATH = orig_sfx_cat
            bgm_catalog._LAST_SFX_FINGERPRINT = orig_fp


if __name__ == "__main__":
    unittest.main()
