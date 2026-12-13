"""Dashboard, insights, comparison, export and upgrade tests.

No test contacts the internet or Gemini. Company data is invented.
"""

import asyncio
import csv
import io
import json
import re
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from bizlens import charts, compare, datasets, db, research
from bizlens.analysis import insights, service, store
from bizlens.analysis.provider import QuotaExceededError
from bizlens.collector import CrawlResult
from bizlens.config import Settings
from bizlens.safety import SafetyPolicy
from bizlens.web.app import JOBS_KEY, create_app
from bizlens.web.security import CSRF_KEY
from tests.test_analysis import GOOD_ANSWER, FakeProvider, claim, database, page
from tests.test_collector import LocalResolver, Site, html, reply

SECRET = "test-secret-key-never-shown"
READY = Settings(gemini_api_key=SECRET, free_tier_confirmed=True)
HOSTILE = '<script>alert("x")</script><img src=x onerror=alert(1)>'
ANSWER = {**GOOD_ANSWER, "business_model": [claim(
    "channels", "Brings parcels within 30 minutes.", "brings parcels within 30 minutes")]}


class WebCase(unittest.IsolatedAsyncioTestCase):

    client_options: dict = {}

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "web.db")
        connection, self.run_id = database(self.path)
        connection.close()
        self.settings = READY
        self.provider = FakeProvider(ANSWER)
        self.built = 0
        self.client = None
        await self.start()

    async def start(self, **options):
        if self.client:
            await self.client.close()

        def factory():
            self.built += 1
            return self.provider
        self.app = create_app(self.path, provider_factory=factory,
                              settings_loader=lambda: self.settings, **options)
        self.client = TestClient(TestServer(self.app), **self.client_options)
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    def db(self):
        connection = db.connect(self.path)
        self.addCleanup(connection.close)
        return connection

    async def page(self, path, status=200):
        response = await self.client.get(path)
        self.assertEqual(response.status, status, path)
        return await response.text()

    async def post(self, path, data, **options):
        data = {"csrf": self.app[CSRF_KEY], **data}
        return await self.client.post(path, data=data, allow_redirects=False, **options)

    async def finish_job(self, response):
        self.assertEqual(response.status, 303, await response.text())
        job_url = response.headers["Location"]
        for _ in range(200):
            state = await (await self.client.get(f"{job_url}/status")).json()
            if state["status"] != "running":
                return state
            await asyncio.sleep(0.02)
        self.fail("job did not finish")

    def analyze(self):
        service.analyze_run(self.db(), self.run_id, FakeProvider(ANSWER))


class TestPages(WebCase):
    SECTIONS = ("overview", "products", "business", "swot", "insights", "competitors",
                "evidence", "history")

    async def test_all_pages_before_and_after_analysis(self):
        for analyzed in (False, True):
            if analyzed:
                self.analyze()
            for path in ["/", "/research", "/compare", "/reports", "/settings",
                         *(f"/c/acme.test/{s}" for s in self.SECTIONS),
                         "/c/acme.test/analyze"]:
                with self.subTest(path=path, analyzed=analyzed):
                    await self.page(path)
        self.assertEqual(self.built, 0, "viewing must never build a provider")

    async def test_unavailable_information_says_not_analyzed_yet(self):
        for section in ("overview", "business", "swot", "insights", "products"):
            with self.subTest(section=section):
                self.assertIn("Not analyzed yet", await self.page(f"/c/acme.test/{section}"))

    async def test_missing_pages(self):
        for path in ("/c/none.com/overview", "/c/acme.test/nothing",
                     "/c/acme.test/overview?run=999", "/jobs/99", "/export/none.com.json"):
            with self.subTest(path=path):
                await self.page(path, 404)

    async def test_quotes_sources_and_filter(self):
        self.analyze()
        evidence = await self.page("/c/acme.test/evidence")
        self.assertIn("Acme Express costs ₹49 per delivery", evidence)
        self.assertIn('href="https://acme.test/" target="_blank" rel="noopener noreferrer"',
                      evidence)
        filtered = await self.page("/c/acme.test/evidence?status=needs_review")
        self.assertIn("No statements have this status", filtered)
        self.assertNotIn('class="statement"', filtered)

    async def test_hostile_website_and_model_text_is_escaped(self):
        connection = self.db()
        self.analyze()
        with connection:
            connection.execute("UPDATE claims SET statement = ? WHERE label = 'company_stated'",
                               (HOSTILE,))
            connection.execute("UPDATE claim_evidence SET excerpt = ?", (HOSTILE,))
            connection.execute("UPDATE pages SET title = ?", (HOSTILE,))
            connection.execute("UPDATE companies SET name = ?", ('"><script>x</script>',))
            connection.execute("UPDATE sources SET url = 'javascript:alert(1)' WHERE id = 1")
        paths = ["/research", "/reports", "/compare", "/export/acme.test.html",
                 *(f"/c/acme.test/{s}" for s in self.SECTIONS), "/c/acme.test/analyze"]
        for path in paths:
            with self.subTest(path=path):
                text = await self.page(path)
                self.assertNotIn("<script>alert", text)
                self.assertNotIn("<script>x</script>", text)
                self.assertNotIn("<img src=x", text)
                self.assertNotIn('href="javascript:', text)

    async def test_api_key_never_reaches_any_page(self):
        self.analyze()
        for path in ["/settings", "/c/acme.test/analyze", "/c/acme.test/evidence",
                     "/export/acme.test.json"]:
            with self.subTest(path=path):
                self.assertNotIn(SECRET, await self.page(path))
        self.assertIn("Detected (never displayed)", await self.page("/settings"))


class TestSecurity(WebCase):

    async def test_post_needs_the_token(self):
        for data in ({}, {"csrf": "wrong"}, {"csrf": "é"}):
            with self.subTest(data=data):
                response = await self.client.post(
                    "/collect", data={"url": "https://example.com", **data})
                self.assertEqual(response.status, 403)
        self.assertEqual(self.app[JOBS_KEY].jobs, {})

    async def test_cross_site_posts_are_refused_even_with_a_token(self):
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                        {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers):
                response = await self.post("/collect", {"url": "https://example.com"},
                                           headers=headers)
                self.assertEqual(response.status, 403)

    async def test_same_origin_post_headers_are_accepted(self):
        origin = f"http://{self.client.host}:{self.client.port}"
        response = await self.post(
            "/review", {"claim": "x", "decision": "approve"},
            headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(response.status, 400)   # reached the handler

    async def test_other_host_names_are_refused(self):
        response = await self.client.get("/research", headers={"Host": "rebound.example:8000"})
        self.assertEqual(response.status, 403)
        self.assertNotIn(self.app[CSRF_KEY], await response.text())

    async def test_security_headers(self):
        headers = (await self.client.get("/research")).headers
        self.assertIn("script-src 'self';", headers["Content-Security-Policy"])
        self.assertEqual(headers["Referrer-Policy"], "same-origin")

    async def test_templates_have_no_inline_scripts(self):
        folder = Path("bizlens/web/templates")
        for template in folder.glob("*.html"):
            text = template.read_text()
            with self.subTest(template=template.name):
                self.assertNotRegex(text, r"<script>(?!\s*</script>)|\son\w+=\"")
                self.assertNotIn("|safe }", text.replace("|safe_url", ""))

    async def test_private_addresses_are_refused_before_a_job_starts(self):
        for url in ("http://127.0.0.1:80", "http://localhost", "file:///etc/passwd",
                    "http://2130706433"):
            with self.subTest(url=url):
                response = await self.post("/collect", {"url": url})
                self.assertEqual(response.status, 400)

    async def test_review_cannot_redirect_elsewhere(self):
        self.analyze()
        connection = self.db()
        with connection:
            connection.execute("UPDATE claims SET label='needs_review' WHERE section LIKE 'business:channels'")
        claim_id = connection.execute(
            "SELECT id FROM claims WHERE label='needs_review'").fetchone()[0]
        response = await self.post("/review", {
            "claim": str(claim_id), "decision": "approve", "back": "https://evil.example/"})
        self.assertEqual(response.headers["Location"], f"/research#claim-{claim_id}")
        self.assertEqual(connection.execute(
            "SELECT label, human_review FROM claims WHERE id=?", (claim_id,)).fetchone()[:],
            ("needs_review", "approved"))


class TestAnalysisFromTheWeb(WebCase):

    async def preview_hash(self):
        text = await self.page("/c/acme.test/analyze")
        self.assertIn("Preview: nothing has been sent", text)
        self.nonce = re.search(r'name="nonce" value="([\w-]+)"', text).group(1)
        return re.search(r'name="payload" value="([0-9a-f]{64})"', text).group(1)

    def form(self, payload, **changes):
        return {"run": str(self.run_id), "step": "profile", "payload": payload,
                "nonce": self.nonce, "consent": "send-one-request", **changes}

    async def test_one_confirmed_request_is_sent_and_saved(self):
        payload = await self.preview_hash()
        state = await self.finish_job(await self.post("/c/acme.test/analyze", self.form(payload)))
        self.assertEqual((state["status"], len(self.provider.calls)), ("done", 1))
        self.assertTrue(state["result_url"].startswith("/c/acme.test/overview"))
        self.assertIsNotNone(store.latest(self.db(), self.run_id, "profile"))

    async def test_nothing_is_sent_without_consent_setup_or_current_preview(self):
        payload = await self.preview_hash()
        for data in (self.form(payload, consent=""), self.form("0" * 64)):
            self.assertEqual((await self.post("/c/acme.test/analyze", data)).status, 400)
        self.settings = Settings(gemini_api_key=SECRET)       # billing not confirmed
        self.assertEqual(
            (await self.post("/c/acme.test/analyze", self.form(payload))).status, 400)
        self.assertNotIn('name="consent"', await self.page("/c/acme.test/analyze"))
        self.assertEqual((self.built, self.provider.calls), (0, []))

    async def test_a_wrong_model_setting_is_hidden_and_sends_nothing(self):
        payload = await self.preview_hash()
        mistake = "Gemini API Key 7"                 # a key's name in the model setting
        self.settings = Settings(gemini_api_key=SECRET, gemini_model=mistake,
                                 free_tier_confirmed=True)
        settings = await self.page("/settings")
        self.assertIn("Not allowed", settings)
        self.assertIn("Remove <code>GEMINI_MODEL</code>", settings)
        preview = await self.page("/c/acme.test/analyze")
        self.assertNotIn('name="consent"', preview)
        for page in (settings, preview):
            self.assertNotIn(mistake, page)
            self.assertNotIn(SECRET, page)
        self.assertEqual(
            (await self.post("/c/acme.test/analyze", self.form(payload))).status, 400)
        self.assertEqual((self.built, self.provider.calls), (0, []))

    async def test_get_never_sends(self):
        await self.page("/c/acme.test/analyze?step=profile&consent=send-one-request")
        self.assertEqual(self.built, 0)

    async def test_quota_error_is_shown_and_not_retried(self):
        self.provider = FakeProvider(QuotaExceededError("Gemini free-tier limit reached."))
        payload = await self.preview_hash()
        state = await self.finish_job(await self.post("/c/acme.test/analyze", self.form(payload)))
        self.assertEqual((state["status"], len(self.provider.calls)), ("failed", 1))
        self.assertIn("free-tier limit reached", state["message"])
        self.assertIn("free-tier limit", await self.page("/c/acme.test/history"))

    async def test_unexpected_error_does_not_leak_details(self):
        self.provider = FakeProvider(RuntimeError(SECRET))
        payload = await self.preview_hash()
        with self.assertLogs("bizlens.jobs", "ERROR") as logs:
            state = await self.finish_job(
                await self.post("/c/acme.test/analyze", self.form(payload)))
        self.assertNotIn(SECRET, state["message"] + " ".join(logs.output))


class TestCollectionFromTheWeb(WebCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.site = Site()
        await self.site.server.start_server()
        self.addAsyncCleanup(self.site.server.close)
        port = self.site.server.port
        await self.start(collector_options={
            "delay": 0, "resolver": LocalResolver(),
            "policy": SafetyPolicy(test_exceptions=frozenset({("127.0.0.1", port)}))})
        self.url = f"http://shop.test:{port}/"

    async def test_collection_saves_a_report_without_using_ai(self):
        self.site.routes.update({"/": html("Home", links=["/about", "/gone"]),
                                 "/about": html("About")})
        state = await self.finish_job(await self.post("/collect", {"url": self.url}))
        self.assertEqual((state["status"], state["pages"]), ("done", 2))
        self.assertEqual(state["failures"][0]["detail"], "HTTP 404")
        self.assertIn("Not analyzed yet", await self.page(state["result_url"]))
        self.assertIn("shop.test", await self.page("/research"))
        self.assertEqual(self.built, 0)

    async def test_refusal_is_explained(self):
        self.site.routes["/"] = reply(status=403)
        state = await self.finish_job(await self.post("/collect", {"url": self.url}))
        self.assertEqual(state["status"], "failed")
        self.assertIn("HTTP 403", state["message"])
        self.assertIn("does not bypass", state["message"])

    async def test_only_one_job_at_a_time(self):
        async def slow(request):
            await asyncio.sleep(5)
        self.site.routes["/"] = slow
        first = await self.post("/collect", {"url": self.url})
        second = await self.post("/collect", {"url": self.url})
        self.assertEqual((first.status, second.status), (303, 409))


def seeded(connection):
    """Add a second invented company to the standard test database."""
    result = CrawlResult(
        requested_url="https://globex.test", resolved_url="https://globex.test/",
        domain="globex.test", status="completed", finished_at="2026-01-02T00:00:00+00:00",
        pages=[page("https://globex.test/", "Globex Foods sells meals online.\n" * 5)])
    return db.save_crawl(connection, result)


class TestCompetitorsAndComparison(WebCase):

    async def test_add_confirm_reject_and_compare(self):
        self.analyze()
        seeded(self.db())
        base = {"run": str(self.run_id)}
        response = await self.post("/c/acme.test/competitors",
                                   {**base, "name": "Globex", "url": "globex.test"})
        self.assertEqual(response.status, 303)
        self.assertIn("Unconfirmed hypothesis", await self.page("/c/acme.test/competitors"))
        url = "/compare?a=acme.test&b=globex.test"
        self.assertIn("unconfirmed hypothesis", await self.page(url))

        for action, expected in (("confirm", "You confirmed these as competitors"),
                                 ("reject", "You rejected this competitor suggestion")):
            await self.post("/c/acme.test/competitors/status",
                            {"name": "Globex", "action": action})
            self.assertIn(expected, await self.page(url))
        text = await self.page(url)
        for title in ("Products and services", "Pricing", "Target audience", "Revenue streams",
                      "Features", "Market positioning", "Strengths", "Weaknesses"):
            self.assertIn(title, text)
        self.assertIn("Not analyzed yet", text)
        self.assertIn("Prices are not compared", text)    # nothing verified yet

    async def test_unrelated_pair_is_not_called_competitors(self):
        connection = self.db()
        seeded(connection)
        first, second = (research.load(connection, d) for d in ("acme.test", "globex.test"))
        result = compare.compare(connection, [first, second])
        self.assertEqual(result["relations"][0]["status"], "unconfirmed")
        self.assertIn("not listed as competitors", result["relations"][0]["message"])
        self.assertTrue(all(r["cells"][0]["state"] != "found" for r in result["rows"]))
        self.assertIn("has not been analyzed yet", result["summary"][1])
        chart = charts.comparison_coverage([first, second], result["labels"])
        self.assertNotIn("figure", chart)
        self.assertIn("has not been analyzed", chart["unavailable"])

    async def test_prices_comparable_only_when_verified_and_alike(self):
        def side(*quotes, decision="approved"):
            claims = [{"label": "company_stated", "human_review": decision,
                       "evidence": [{"excerpt": q}]} for q in quotes]
            return {"products": [{"name": "p", "fields": [
                {"key": "pricing", "claims": claims, "state": "found", "message": ""}]}],
                    "profile": {}}
        month = "The plan costs ₹49 per month"
        self.assertIn("All verified prices are in INR per month",
                      compare.price_note([side(month), side("₹99 per month")]))
        for a, b in ((side(month, decision=None), side(month)),
                     (side(month, decision="rejected"), side(month)),
                     (side(month), {"products": [], "profile": None})):
            self.assertIn("Prices are not compared", compare.price_note([a, b]))
        for other in ("₹499 per year", "$9 per month", "The plan costs ₹49"):
            self.assertIn("Not directly comparable",
                          compare.price_note([side(month), side(other)]))
        self.assertIn("Not directly comparable",
                      compare.price_note([side("$9 per month"), side("$12 per month")]))


def four_claims(connection, run_id):
    answer = {**GOOD_ANSWER, "business_model": [claim(
        "channels", "Brings parcels within 30 minutes.", "brings parcels within 30 minutes")]}
    service.analyze_run(connection, run_id, FakeProvider(answer))
    return {c["section"]: c["id"] for c in store.load_claims(
        connection, store.latest(connection, run_id, "profile")["id"])}


class TestInsights(WebCase):

    async def test_insights_are_labelled_and_market_claims_rejected(self):
        connection = self.db()
        ids = four_claims(connection, self.run_id)
        basis = [ids["product:Acme Express:description"]]

        def item(category, statement, kind="interpretation"):
            return {"category": category, "statement": statement, "kind": kind, "basis": basis}
        provider = FakeProvider({"items": [
            item("differentiation", "The quick parcels may set it apart."),
            item("positioning", "The quick parcels are central."),
            item("risks", "The promise of parcels within 30 minutes may be hard to keep."),
            item("positioning", "The company is the market leader in parcels."),
            item("growth", "The parcels may increase profit.", "hypothesis"),
            item("risks", "The parcels face problems."),
        ]})
        report = service.analyze_reasoned(connection, self.run_id, "insights", provider)
        self.assertEqual(
            [(c.section, c.label) for c in report.insights],
            [("insights:differentiation", "interpretation"),
             ("insights:positioning", "interpretation"),
             # A risk is always a hypothesis, whatever the model called it.
             ("insights:risks", "hypothesis")])
        self.assertEqual(len(report.rejected), 3)
        self.assertEqual(sum("financial or market" in r["reason"] for r in report.rejected), 2)
        text = await self.page("/c/acme.test/insights")
        self.assertIn("The quick parcels may set it apart.", text)
        self.assertIn("What information is missing", text)
        self.assertIn("Reasoned from 1 claim", text)

    def test_prompt_forbids_financial_estimates(self):
        self.assertIn("Never state or estimate revenue", insights.SYSTEM)


class TestExports(WebCase):

    async def test_csv_zip_has_datasets_and_blocks_formulas(self):
        self.analyze()
        connection = self.db()
        with connection:
            connection.execute("UPDATE claim_evidence SET excerpt = '=HYPERLINK(1)'")
        response = await self.client.get("/export/acme.test.csv.zip")
        archive = zipfile.ZipFile(io.BytesIO(await response.read()))
        for name in ("company", "products_and_services", "website_pages",
                     "claims_and_evidence", "competitors", "comparison_metrics"):
            self.assertIn(f"{name}.csv", archive.namelist())
        rows = list(csv.DictReader(io.StringIO(
            archive.read("claims_and_evidence.csv").decode())))
        self.assertTrue(any(r["excerpt"] == "'=HYPERLINK(1)" for r in rows))

    async def test_json_and_html(self):
        self.analyze()
        data = json.loads(await self.page("/export/acme.test.json"))
        row = next(r for r in data["datasets"]["claims_and_evidence"] if r["excerpt"])
        self.assertTrue(row["source_url"] and row["accessed_at"] and row["source_name"])
        report = await self.page("/export/acme.test.html")
        self.assertIn("Missing information", report)
        response = await self.client.get("/export/acme.test.html")
        self.assertIn("attachment", response.headers["Content-Disposition"])

    async def test_coverage_has_no_percentage_for_unanalyzed_areas(self):
        frame = datasets.coverage(research.load(self.db(), "acme.test"))
        self.assertTrue(frame["percent_with_information"].isna().all())


class TestUpgradeFromVersion3(unittest.TestCase):

    def test_phase_4_database_upgrades_and_keeps_links(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "v3.db"
            old = sqlite3.connect(path)
            old.executescript((Path(__file__).parent / "fixtures" / "schema_v3.sql").read_text())
            old.executescript("""
              INSERT INTO companies VALUES (1,'acme.test','Acme','u','t');
              INSERT INTO crawl_runs VALUES (1,1,'u','u','completed','t','t','[]');
              INSERT INTO analyses (id,crawl_run_id,kind,engine,created_at,status,prompt_version)
                VALUES (1,1,'profile','x','t','saved','phase3'),
                       (2,1,'swot','x','t','saved','phase4-swot-1');
              UPDATE analyses SET based_on_id=1 WHERE id=2;
              INSERT INTO claims (id,crawl_run_id,analysis_id,section,statement,label)
                VALUES (1,1,1,'overview:industry','a','interpretation'),
                       (2,1,2,'swot:strengths','b','hypothesis');
              INSERT INTO claim_basis VALUES (2,1);
              INSERT INTO competitors (company_id,name,status,url)
                VALUES (1,'Globex','user_confirmed','https://globex.test');
            """)
            old.commit()
            old.close()
            connection = db.connect(path)
            self.addCleanup(connection.close)
            one = lambda sql: [tuple(r) for r in connection.execute(sql)]
            self.assertEqual(one("PRAGMA user_version"), [(db.SCHEMA_VERSION,)])
            self.assertEqual(one("PRAGMA foreign_key_check"), [])
            self.assertEqual(one("SELECT id, based_on_id FROM analyses"), [(1, None), (2, 1)])
            self.assertEqual(one("SELECT * FROM claim_basis"), [(2, 1)])
            self.assertEqual(one("SELECT COUNT(*) FROM claims"), [(2,)])
            self.assertEqual(one("SELECT name, status, url FROM competitors"),
                             [("Globex", "user_confirmed", "https://globex.test")])
            connection.execute("UPDATE competitors SET status='user_rejected'")
            connection.execute("INSERT INTO analyses (crawl_run_id,kind,engine,created_at,"
                               "status,prompt_version) VALUES (1,'insights','e','t','saved','v')")
            self.assertEqual(len(list((Path(folder) / "backups").glob("v3-v3-*.db"))), 1)


if __name__ == "__main__":
    unittest.main()
