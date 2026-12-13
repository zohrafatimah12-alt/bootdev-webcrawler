"""Pages must not suggest AI works for a visitor when it does not."""

import unittest

from bizlens.config import Settings
from tests.test_dashboard import SECRET, WebCase
from tests.test_public_turso import PublicCase

NOTICE = "AI analysis is currently unavailable on this public demo."
WORKING = "AI analysis uses a small shared free allowance."


class TestPublicDemo(PublicCase):

    async def test_every_page_says_ai_is_unavailable_when_it_is_not_set_up(self):
        await self.collect("a.test")
        self.settings = Settings(gemini_api_key=SECRET)          # not confirmed
        for path in ("/research", "/guide", "/privacy", "/compare", "/reports",
                     "/c/a.test/overview", "/c/a.test/analyze"):
            with self.subTest(path=path):
                page = await self.get(path)
                self.assertIn(NOTICE, page)
                self.assertNotIn(WORKING, page)
        preview = await self.get("/c/a.test/analyze")
        self.assertIn("Read the exact text that would be sent", preview)
        self.assertNotIn('name="consent"', preview)
        self.assertIn("(Needs AI)", await self.get("/guide"))
        self.assertEqual((self.built, self.provider.calls), (0, []))

    async def test_an_ineligible_or_unknown_visitor_is_told_too(self):
        for country in ("DE", ""):
            self.country = country
            self.assertIn(NOTICE, await self.get("/research"))

    async def test_the_notice_goes_when_ai_really_is_open(self):
        page = await self.get("/research")
        self.assertNotIn(NOTICE, page)
        self.assertIn(WORKING, page)
        self.assertNotIn("(Needs AI)", await self.get("/guide"))

    async def test_the_landing_page_says_so(self):
        page = await self.get("/")
        self.assertIn("AI analysis is currently unavailable", page)


class TestLocalCopy(WebCase):

    async def test_no_public_demo_notice_on_your_own_computer(self):
        self.settings = Settings()
        for path in ("/research", "/guide"):
            self.assertNotIn(NOTICE, await self.page(path))


if __name__ == "__main__":
    unittest.main()
