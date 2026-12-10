import re
import unittest

from aiohttp.test_utils import TestClient, TestServer

from bizlens.web.app import STATIC_DIR, create_app


class TestWebApp(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.client = TestClient(TestServer(create_app()))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_home_page(self):
        response = await self.client.get("/")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "text/html")
        self.assertIn('id="company-url"', await response.text())
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    async def test_local_assets_load(self):
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        css = (STATIC_DIR / "css" / "styles.css").read_text(encoding="utf-8")
        css += (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")
        paths = set(re.findall(r'["\'](/static/[^"\']+)["\']', html + css))
        self.assertGreaterEqual(len(paths), 5)
        for path in paths:
            with self.subTest(path=path):
                response = await self.client.get(path)
                self.assertEqual(response.status, 200)

    async def test_static_route_blocks_path_traversal(self):
        response = await self.client.get("/static/..%2Fapp.py")
        self.assertIn(response.status, (403, 404))


class TestLandingPage(unittest.TestCase):

    def setUp(self):
        self.html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    def test_in_page_links_have_targets(self):
        targets = set(re.findall(r'\sid="([^"]+)"', self.html))
        links = set(re.findall(r'href="#([^"]+)"', self.html))
        self.assertEqual(links - targets, set())

    def test_every_artwork_slot_has_a_drawing(self):
        script = (STATIC_DIR / "js" / "art.js").read_text(encoding="utf-8")
        for name in re.findall(r'data-art="([^"]+)"', self.html):
            with self.subTest(art=name):
                self.assertRegex(script, rf'(?m)^\s+"?{name}"?: \(\) =>')

    def test_url_form_hands_over_to_the_dashboard_without_crawling(self):
        self.assertIn('action="/research" method="get"', self.html)
        self.assertIn("You confirm before anything runs", self.html)


if __name__ == "__main__":
    unittest.main()
