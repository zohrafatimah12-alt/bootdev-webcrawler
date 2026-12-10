"""Regression tests for causes of thin research found in a real collection.

Page text here is invented.
"""

import unittest


from bizlens.analysis import profile, prompts
from bizlens.analysis.evidence import find_excerpt, is_free, shows_price
from bizlens.extract import classify_link, classify_page, extract_content, skip_reason
from bizlens.robots import RobotsRules
from tests.test_analysis import claim
from tests.test_collector import CollectorTestCase, html, reply


class TestAddresses(unittest.TestCase):

    def test_underscore_addresses_are_recognised(self):
        self.assertEqual(classify_page("https://a.test/terms_of_service")[0], "legal")
        self.assertEqual(classify_page("https://a.test/privacy_policy")[0], "legal")
        for path in ("/users/sign_in", "/users/sign_up", "/join"):
            self.assertEqual(skip_reason(f"https://a.test{path}"), "account_or_cart_page")

    def test_business_pages_are_recognised_and_ranked(self):
        for path, kind in (("catalog", "products"), ("paths", "products"),
                           ("subscriptions", "pricing"), ("use-cases", "solutions"),
                           ("industries", "solutions"), ("integrations", "partners"),
                           ("how-it-works", "partners"), ("our-story", "about"),
                           ("newsroom", "press"), ("culture", "careers")):
            with self.subTest(path=path):
                self.assertEqual(classify_page(f"https://a.test/{path}")[0], kind)

    def test_link_words_help_when_the_address_does_not(self):
        self.assertEqual(classify_link("https://a.test/p/17", "About us")[0], "about")
        self.assertEqual(classify_link("https://a.test/p/17", "Click here")[0], "other")


class TestExtraction(unittest.TestCase):

    def test_icon_names_and_placeholders_are_removed(self):
        content = extract_content(
            "<body><p><span class='material-icons'>check</span>Free hosting included</p>"
            "<div>Loading...</div><div>No results found.</div></body>")
        self.assertEqual((content["text"], content["placeholders"]),
                         ("Free hosting included", 2))


def row(path, text, description="", kind="other", number=1):
    return {"url": f"https://a.test/{path}", "page_type": kind, "depth": 1, "title": "t",
            "text": text, "meta_description": description, "source_id": number,
            "source_type": "company_website"}


class TestSelection(unittest.TestCase):

    def test_terms_logins_and_listing_variants_are_not_sent(self):
        listing = "\n".join(f"Learning path number {n} for builders" for n in range(20))
        pages = prompts.select_pages([
            row("terms_of_service", "You agree to these long terms. " * 300),
            row("users/sign_in", "Sign in to continue using your account today. " * 5),
            row("paths", listing), row("paths?list=ai", listing + "\nExtra line"),
            row("subscriptions", "Starter\nNo cost\nPro\n$29 / month\n" + "Plan details. " * 20)])
        self.assertEqual([p.url.rsplit("/", 1)[1] for p in pages], ["subscriptions", "paths"])

    def test_page_description_is_sent_once_and_can_be_quoted(self):
        text = "Welcome to the learning site for builders everywhere. " * 3
        pages = prompts.select_pages([
            row("", text, "Acme Learn teaches cloud skills to teams.", "home"),
            row("catalog", text + "Catalog", "Acme Learn teaches cloud skills to teams.",
                number=2)])
        self.assertEqual(sum("teaches cloud skills" in p.sent_text for p in pages), 1)
        report = profile.verify({"overview": [claim(
            "what_it_does", "Teaches cloud skills to teams.",
            "teaches cloud skills to teams")], "business_model": [], "products": []}, pages)
        self.assertEqual(report.overview[0].label, "company_stated")


class TestShortLabels(unittest.TestCase):
    TEXT = "Starter\nNo cost\nThere is no cost to start\nPro\n$29 / month"

    def test_only_whole_two_word_lines_may_be_short(self):
        self.assertEqual(find_excerpt(self.TEXT, "No cost"), "No cost")
        for quote in ("Starter", "Cost Pro"):
            with self.subTest(quote=quote):
                self.assertIsNone(find_excerpt(self.TEXT, quote))
        self.assertIsNone(find_excerpt("We charge no fee at all", "no fee"))

    def test_no_cost_counts_as_a_price_but_needs_review(self):
        self.assertTrue(is_free("No cost"))
        self.assertTrue(shows_price("No cost"))
        pages = prompts.select_pages([row("subscriptions",
                                          self.TEXT + "\n" + "Plan details here. " * 20)])
        report = profile.verify({"overview": [], "business_model": [], "products": [
            {"name": "Starter", "claims": [claim("pricing", "No cost.", "No cost")]}]}, pages)
        (kept,) = report.products[0].claims
        self.assertEqual(kept.label, "needs_review")
        self.assertIn("short label", kept.review_note)

    def test_prompt_asks_for_complete_coverage_without_inventing(self):
        self.assertIn("Be thorough", prompts.SYSTEM)
        self.assertIn("Never invent", prompts.SYSTEM)


class TestSitemaps(CollectorTestCase):

    def xml(self, *paths, index=False):
        tag = "sitemapindex" if index else "urlset"
        body = "".join(f"<url><loc>{self.base}{p}</loc></url>" for p in paths)
        return reply(text=f"<?xml version='1.0'?><{tag}>{body}</{tag}>",
                     content_type="application/xml")

    async def test_unlinked_important_pages_are_found(self):
        self.site.routes.update({
            "/": html("Home"), "/about": html("About"), "/pricing": html("Pricing"),
            "/blog/post-1": html("Post"), "/sitemap.xml": self.xml(
                "/about", "/pricing", "/blog/post-1", "/login", "/terms")})
        result = await self.run_collect()
        self.assertEqual(self.paths(result), {"/", "/about", "/pricing"})
        self.assertEqual(result.failures, [])

    async def test_robots_sitemap_and_index_are_followed_within_the_site(self):
        self.site.routes.update({
            "/robots.txt": reply(text=f"User-agent: *\nDisallow: /products\n"
                                      f"Sitemap: {self.base}/maps.xml"),
            "/maps.xml": self.xml("/child.xml", index=True),
            "/child.xml": reply(text=f"<urlset><url><loc>{self.base}/about</loc></url>"
                                     f"<url><loc>{self.base}/products</loc></url>"
                                     "<url><loc>http://other.test/about</loc></url></urlset>",
                                content_type="text/xml"),
            "/": html("Home"), "/about": html("About"), "/products": html("Products")})
        result = await self.run_collect()
        self.assertEqual(self.paths(result), {"/", "/about"})
        self.assertNotIn("shop.test/products", self.site.hits)
        self.assertFalse([h for h in self.site.hits if h.startswith("other.test")])

    async def test_sitemap_cannot_reach_a_private_address(self):
        secret = f"http://127.0.0.1:{self.forbidden.server.port}/secret"
        self.site.routes.update({
            "/robots.txt": reply(text=f"User-agent: *\nSitemap: {secret}"),
            "/": html("Home"), "/sitemap.xml": reply(status=302, headers={"Location": secret})})
        await self.run_collect()
        self.assertEqual(self.forbidden.hits, [])

    async def test_listing_variants_do_not_fill_the_limit(self):
        listing = "".join(f"<p>Path {n} for people who build things</p>" for n in range(20))
        self.site.routes.update({
            "/": html("Home", links=[f"/paths?list={n}" for n in range(8)] + ["/about"]),
            "/paths": html("Paths", body=listing), "/about": html("About")})
        result = await self.run_collect(max_pages=4, max_concurrency=1)
        self.assertEqual(sum("/paths" in p.url for p in result.pages), 1)
        self.assertLessEqual(sum("/paths" in h for h in self.site.hits), 2)

    def test_robots_parser_lists_sitemaps(self):
        rules = RobotsRules.parse("Sitemap: https://a.test/s.xml\nUser-agent: *\n", "x")
        self.assertEqual(rules.sitemaps, ["https://a.test/s.xml"])


if __name__ == "__main__":
    unittest.main()
