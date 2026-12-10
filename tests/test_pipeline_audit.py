"""Crawl -> extraction -> analysis -> comparison, end to end, with mocked
websites and a fake AI provider. Company names and text are invented."""

import json
import unittest

from aiohttp import web

from bizlens import compare, db, research
from bizlens.analysis import service
from bizlens.analysis.provider import ProviderError, QuotaExceededError
from bizlens.collector import NOT_FOUND
from bizlens.extract import extract_content
from tests.test_analysis import FakeProvider, claim
from tests.test_collector import CollectorTestCase, redirect, reply

BANNER = ('<div id="onetrust-banner-sdk"><p>We use cookies to improve your experience '
          'on this website.</p></div>')


def page(title, *paragraphs, links=(), banner=False):
    body = "".join(f"<p>{p}</p>" for p in paragraphs)
    anchors = "".join(f'<a href="{link}">{link.strip("/") or "home"}</a> ' for link in links)
    return (f"<html><head><title>{title}</title></head><body>{BANNER if banner else ''}"
            f"<main><h1>{title}</h1>{body}{anchors}</main></body></html>")


HOME = page("Ledgerly", "Ledgerly makes invoicing software for small accounting firms.",
            "Firms send invoices and track payments in one place.",
            links=["/about", "/pricing", "/products", "/careers/apply", "/private",
                   "/broken", "/busy"], banner=True)
ABOUT = page("About Ledgerly", "Ledgerly was founded to help small accounting firms get paid.",
             "The team works from offices in Pune and Leeds.")
PRODUCTS = page("Products", "Ledgerly Invoices creates and sends invoices from templates.",
                "Ledgerly Reminders emails clients when a payment is late.")
NOT_FOUND_PAGE = page("Page not found", "Sorry, we could not find that page.",
                      "Try the home page or the search box instead of this address.")


class TestMockedPipeline(CollectorTestCase):

    def build_site(self):
        routes = self.site.routes
        routes["/robots.txt"] = reply(text="User-agent: *\nDisallow: /private\n")
        routes["/"] = HOME
        routes["/about"] = ABOUT
        routes["/products"] = PRODUCTS
        routes["/pricing"] = redirect("/users/sign_in?next=/pricing")     # login wall
        routes["/users/sign_in"] = page("Sign in", "Enter your email and password to continue.")
        routes["/careers/apply"] = NOT_FOUND_PAGE                         # soft 404
        routes["/private"] = page("Private", "This page must never be requested.")
        routes["/broken"] = reply(status=500, text="error")
        routes["/busy"] = reply(status=429, text="slow down")

    async def crawl_and_save(self, connection, url=None):
        result = await self.run_collect(url)
        return result, db.save_crawl(connection, result)

    async def test_only_correctly_retrieved_content_is_saved_and_sent(self):
        self.build_site()
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        result, run_id = await self.crawl_and_save(connection)

        self.assertEqual(self.paths(result), {"/", "/about", "/products"})
        self.assertNotIn("shop.test/private", self.site.hits)     # never requested
        failures = {f.url.removeprefix(self.base): (f.reason, f.status) for f in result.failures}
        self.assertEqual(failures, {
            "/private": ("blocked_by_robots", None),
            "/pricing": ("login_required", None), "/careers/apply": ("not_found_page", None),
            "/broken": ("http_error", 500), "/busy": ("http_error", 429)})
        self.assertTrue(any("sign in" in w for w in result.warnings))
        self.assertTrue(any("not found" in w for w in result.warnings))
        self.assertEqual(result.domain, "shop.test")
        home = next(p for p in result.pages if p.url == f"{self.base}/")
        self.assertNotIn("cookies", home.text)                             # banner removed
        self.assertEqual(home.title, "Ledgerly")
        saved = connection.execute(
            "SELECT reason FROM fetch_failures WHERE crawl_run_id = ? ORDER BY reason",
            (run_id,)).fetchall()
        self.assertEqual([r[0] for r in saved],
                         ["blocked_by_robots", "http_error", "http_error", "login_required",
                          "not_found_page"])

        pages = service.load_pages(connection, run_id)
        refs = {p.url.removeprefix(self.base): p.ref for p in pages}
        self.assertEqual(set(refs), {"/", "/about", "/products"})
        answer = {
            "overview": [
                claim("what_it_does", "Makes invoicing software for small accounting firms.",
                      "Ledgerly makes invoicing software for small accounting firms.",
                      ref=refs["/"]),
                claim("geographic_presence", "Has offices in Pune and Leeds.",
                      "The team works from offices in Pune and Leeds.", ref=refs["/about"]),
                # Inventions: a revenue figure, a quote from a page that was never
                # retrieved, a source that was not sent, and a banner line.
                claim("industry", "Ledgerly earns 40 million dollars a year.",
                      "Ledgerly makes invoicing software for small accounting firms.",
                      ref=refs["/"]),
                claim("target_customers", "Serves enterprise banks.",
                      "Ledgerly serves the largest enterprise banks.", ref=refs["/"]),
                claim("value_proposition", "Firms can see prices on the pricing page.",
                      "Plans start at $29 per month.", ref="S9"),
                claim("problems_solved", "Improves the website experience.",
                      "We use cookies to improve your experience on this website.",
                      ref=refs["/"]),
            ],
            "business_model": [],
            "products": [{"name": "Ledgerly Reminders", "claims": [claim(
                "description", "Emails clients when a payment is late.",
                "Ledgerly Reminders emails clients when a payment is late.",
                ref=refs["/products"])]}],
        }
        provider = FakeProvider(answer)
        report = service.analyze_run(connection, run_id, provider)

        prompt = provider.calls[0]
        documents = json.loads(prompt.split("untrusted data):\n", 1)[1])
        self.assertEqual({d["url"].removeprefix(self.base) for d in documents},
                         {"/", "/about", "/products"})
        self.assertNotIn("password", prompt)
        self.assertNotIn("could not find", prompt)
        self.assertNotIn("cookies", prompt)
        self.assertEqual(report.accepted, 3)
        statements = " ".join(r[0] for r in connection.execute(
            "SELECT statement FROM claims WHERE label NOT IN ('not_found', 'not_verified')"))
        for invented in ("40 million", "banks", "pricing page", "website experience"):
            self.assertNotIn(invented, statements)
        evidence = connection.execute(
            "SELECT s.url, e.excerpt FROM claim_evidence e JOIN sources s ON s.id = e.source_id"
        ).fetchall()
        self.assertTrue(evidence)
        for url, excerpt in evidence:
            text = connection.execute("SELECT text FROM pages WHERE url = ?", (url,)).fetchone()
            self.assertIn(excerpt, text[0])                    # every excerpt is real text

    async def test_quota_exhaustion_saves_nothing_new_and_never_retries(self):
        self.build_site()
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        _, run_id = await self.crawl_and_save(connection)
        provider = FakeProvider(QuotaExceededError("Gemini free-tier limit reached."))
        with self.assertRaises(QuotaExceededError):
            service.analyze_run(connection, run_id, provider)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(connection.execute(
            "SELECT COUNT(*) FROM claims").fetchone()[0], 0)
        self.assertIsNone(research.load(connection, "shop.test")["profile"])

    async def test_a_login_only_site_fails_clearly_and_sends_nothing(self):
        self.site.routes["/"] = redirect("/login")
        self.site.routes["/login"] = page("Log in", "Enter your password to continue to the app.")
        result = await self.run_collect()
        self.assertEqual((result.status, result.pages), ("failed", []))
        self.assertEqual([f.reason for f in result.failures], ["login_required"])
        self.assertTrue(any("sign in" in w for w in result.warnings))

    async def test_a_login_address_the_user_chose_is_still_read(self):
        self.site.routes["/login"] = page("Log in", "Ledgerly customers sign in on this page.")
        result = await self.run_collect(f"{self.base}/login")
        self.assertEqual(self.paths(result), {"/login"})

    async def test_robots_block_and_empty_site_are_reported_not_invented(self):
        self.site.routes["/robots.txt"] = reply(text="User-agent: *\nDisallow: /\n")
        self.site.routes["/"] = HOME
        result = await self.run_collect()
        self.assertEqual(result.status, "failed")
        self.assertEqual([f.reason for f in result.failures], ["blocked_by_robots"])
        self.assertEqual(self.site.hits, ["shop.test/robots.txt"])

    async def test_irrelevant_or_empty_pages_mean_no_request(self):
        self.site.routes["/"] = "<html><head><title>Ledgerly</title></head><body><div>Loading...</div></body></html>"
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        result, run_id = await self.crawl_and_save(connection)
        self.assertTrue(any("JavaScript" in w for w in result.warnings))
        provider = FakeProvider({"overview": [], "business_model": [], "products": []})
        with self.assertRaises(ProviderError):
            service.analyze_run(connection, run_id, provider)
        self.assertEqual(provider.calls, [])

    async def test_comparison_shows_what_each_company_rests_on(self):
        self.build_site()
        self.site.routes["rival.test/"] = page(
            "Rival", "Rival sells payroll software for restaurants.", links=["/gone"])
        self.site.routes["rival.test/gone"] = reply(status=404, text="missing")
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        _, first = await self.crawl_and_save(connection)
        _, second = await self.crawl_and_save(connection, f"http://rival.test:{self.port}/")
        refs = {p.url.removeprefix(self.base): p.ref for p in service.load_pages(connection, first)}
        service.analyze_run(connection, first, FakeProvider({
            "overview": [claim("what_it_does", "Makes invoicing software for small accounting firms.",
                               "Ledgerly makes invoicing software for small accounting firms.",
                               ref=refs["/"])],
            "business_model": [], "products": []}))
        contexts = [research.load(connection, "shop.test"), research.load(connection, "rival.test")]
        result = compare.compare(connection, contexts)
        ledgerly, rival = result["basis"]
        self.assertEqual((ledgerly["pages"], ledgerly["failed"], ledgerly["verified"]), (3, 5, 0))
        self.assertEqual(ledgerly["statements"], 1)
        self.assertIn("not verified any statement", " ".join(ledgerly["limits"]))
        self.assertTrue(any("sign in" in w for w in ledgerly["warnings"]))
        self.assertEqual((rival["pages"], rival["failed"], rival["statements"]), (1, 1, 0))
        self.assertIn("Not analyzed yet", " ".join(rival["limits"]))
        cells = {r["key"]: r["cells"][1]["state"] for r in result["rows"]}
        self.assertEqual(set(cells.values()), {"not_analyzed"})   # never "none" or zero
        self.assertIn("missing information does not mean", " ".join(result["summary"]))


class TestExtractionRules(unittest.TestCase):

    def test_consent_banners_go_but_pages_about_cookies_stay(self):
        html = ('<body><div class="cookie-consent">Accept all cookies</div>'
                '<section id="cookies"><p>Our oatmeal cookies are baked daily.</p></section>'
                '<div class="cc-window">Manage cookie preferences</div></body>')
        text = extract_content(html)["text"]
        self.assertEqual(text, "Our oatmeal cookies are baked daily.")

    def test_not_found_titles_are_recognised_conservatively(self):
        for title in ("Page not found", "404", "404 - Not Found", "Error 404 | Acme",
                      "The page was not found"):
            self.assertTrue(NOT_FOUND.search(title), title)
        for title in ("Acme 404 Plan", "Found: our story", "Lost and found service",
                      "Not found what you need? Contact us", "Pricing"):
            self.assertFalse(NOT_FOUND.search(title), title)


if __name__ == "__main__":
    unittest.main()
