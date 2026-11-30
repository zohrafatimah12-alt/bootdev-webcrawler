"""Phase 8: workspace, isolation, versions, reviews, comparison and reports.

No test contacts the internet or Gemini. Company data is invented.
"""

import csv
import io
import json
import re
import sqlite3
import unittest
import zipfile

from bizlens import charts, compare, db, research
from bizlens.analysis import service, store
from bizlens.analysis.provider import ProviderError, ProviderResult
from bizlens.collector import CrawlResult
from tests.test_analysis import GOOD_ANSWER, FakeProvider, claim, database, page
from tests.test_dashboard import ANSWER, WebCase

GLOBEX_TEXT = ("Globex Meals sells cooked dinners to offices.\n"
               "Globex Meals costs ₹120 per order.\n"
               "Offices order through the Globex portal every day.\n")


def add_company(connection, domain, text, finished="2026-03-05T00:00:00+00:00"):
    return db.save_crawl(connection, CrawlResult(
        requested_url=f"https://{domain}", resolved_url=f"https://{domain}/", domain=domain,
        status="completed", finished_at=finished, started_at=finished,
        pages=[page(f"https://{domain}/", text)]))


GLOBEX_ANSWER = {"overview": [
    claim("company_name", "Globex Meals", "Globex Meals sells cooked dinners"),
    claim("industry", "Cooked dinners for offices.", "sells cooked dinners to offices",
          "interpretation")],
    "business_model": [], "products": []}


def second_version(connection, run_id):
    """Same company, one statement reworded, one gone, one new."""
    answer = {"overview": [
        GOOD_ANSWER["overview"][0],
        claim("what_it_does", "Delivers groceries to homes.", "delivers groceries to homes"),
        claim("target_customers", "Busy families.", "parcels within 30 minutes for busy families"),
    ], "business_model": [], "products": GOOD_ANSWER["products"]}
    service.analyze_run(connection, run_id, FakeProvider(answer))


class TwoCompanies(WebCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.connection = self.db()
        service.analyze_run(self.connection, self.run_id, FakeProvider(ANSWER))
        self.globex_run = add_company(self.connection, "globex.test", GLOBEX_TEXT)
        service.analyze_run(self.connection, self.globex_run, FakeProvider(GLOBEX_ANSWER))

    def version_ids(self, domain="acme.test"):
        company = research.load(self.connection, domain)["company"]["id"]
        return [v["id"] for v in research.versions(self.connection, company)]


class TestWorkspace(TwoCompanies):

    async def cards(self, query=""):
        text = await self.page(f"/research?{query}")
        grid = text.split('class="company-grid"')[1].split("</main>")[0]
        return sorted(set(re.findall(r'href="/c/([\w.-]+)/overview"', grid)))

    async def test_search_and_filters(self):
        self.assertEqual(await self.cards(), ["acme.test", "globex.test"])
        self.assertEqual(await self.cards("q=globex+meals"), ["globex.test"])
        self.assertEqual(await self.cards("q=ACME"), ["acme.test"])
        self.assertEqual(await self.cards("industry=Cooked+dinners+for+offices."),
                         ["globex.test"])
        self.assertEqual(await self.cards("q=nobody"), [])
        self.assertEqual(await self.cards("since=2999-01-01"), [])
        self.assertIn("No company matches", await self.page("/research?q=nobody"))

    async def test_status_and_dates_are_shown(self):
        text = await self.page("/research")
        for expected in ("Latest research", "Analyzed", "Companies researched",
                         "New version", "Not available"):
            self.assertIn(expected, text)

    async def test_switcher(self):
        response = await self.client.get(
            "/switch?company=globex.test&section=swot", allow_redirects=False)
        self.assertEqual(response.headers["Location"], "/c/globex.test/swot")
        response = await self.client.get(
            "/switch?company=acme.test&section=../../x", allow_redirects=False)
        self.assertEqual(response.headers["Location"], "/c/acme.test/overview")
        await self.page("/switch?company=evil.test", 404)


class TestIsolation(TwoCompanies):

    async def test_no_page_or_export_mixes_companies(self):
        for path in [f"/c/acme.test/{s}" for s in ("overview", "products", "business",
                                                    "evidence")] \
                + ["/export/acme.test.json", "/export/acme.test.html"]:
            with self.subTest(path=path):
                text = await self.page(path)
                self.assertNotIn("cooked dinners", text)
                self.assertNotIn("globex.test/", text)

    async def test_another_companys_version_or_run_cannot_be_opened(self):
        other = self.version_ids("globex.test")[0]
        for path in (f"/c/acme.test/overview?version={other}",
                     f"/c/acme.test/overview?run={self.globex_run}",
                     f"/export/acme.test.json?version={other}",
                     f"/c/acme.test/diff?old={self.version_ids()[0]}&new={other}",
                     "/c/acme.test/overview?version=abc"):
            with self.subTest(path=path):
                await self.page(path, 404)

    async def test_database_refuses_cross_company_evidence(self):
        acme = self.connection.execute(
            "SELECT c.id FROM claims c WHERE c.crawl_run_id = ? LIMIT 1",
            (self.run_id,)).fetchone()[0]
        foreign = self.connection.execute(
            "SELECT source_id FROM pages WHERE crawl_run_id = ?",
            (self.globex_run,)).fetchone()[0]
        with self.assertRaisesRegex(sqlite3.IntegrityError, "different company"):
            self.connection.execute(
                "INSERT INTO claim_evidence (claim_id, source_id, excerpt) "
                "VALUES (?, ?, 'x quote')", (acme, foreign))
        self.assertEqual(db.check(self.connection), [])

    async def test_duplicate_evidence_is_refused(self):
        row = tuple(self.connection.execute(
            "SELECT claim_id, source_id, excerpt FROM claim_evidence LIMIT 1").fetchone())
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO claim_evidence (claim_id, source_id, excerpt) VALUES (?, ?, ?)",
                row)


class TestVersions(TwoCompanies):

    async def test_old_versions_reopen_without_any_provider(self):
        second_version(self.connection, self.run_id)
        old, new = self.version_ids()
        self.built = 0
        first = await self.page(f"/c/acme.test/overview?version={old}")
        self.assertIn("Delivers groceries to homes in Pune.", first)
        self.assertIn("older saved version", first)
        self.assertIn(f"/c/acme.test/products?version={old}", first)
        latest = await self.page("/c/acme.test/overview")
        self.assertNotIn("Delivers groceries to homes in Pune.", latest)
        self.assertNotIn("older saved version", latest)
        timeline = await self.page("/c/acme.test/history")
        self.assertIn("Version 1", timeline)
        self.assertIn("Version 2", timeline)
        self.assertEqual(self.built, 0)

    async def test_diff_reports_added_removed_changed(self):
        second_version(self.connection, self.run_id)
        old, new = self.version_ids()
        result = research.compare_versions(
            research.load(self.connection, "acme.test", analysis_id=old),
            research.load(self.connection, "acme.test", analysis_id=new))
        statements = lambda key, side: sorted(i[side]["statement"] for i in result[key])
        self.assertEqual(statements("added", "new"), ["Busy families."])
        self.assertEqual(statements("removed", "old"), ["Brings parcels within 30 minutes."])
        self.assertEqual(statements("changed", "new"), ["Delivers groceries to homes."])
        self.assertEqual(len(result["unchanged"]), 3)
        text = await self.page(f"/c/acme.test/diff?old={old}&new={new}")
        self.assertIn("Changed wording", text)
        self.assertIn("Choose two versions",
                      await self.page(f"/c/acme.test/diff?old={old}&new={old}", 400))

    async def test_new_analysis_never_destroys_the_old_one(self):
        before = [tuple(r) for r in self.connection.execute("SELECT * FROM claims ORDER BY id")]
        second_version(self.connection, self.run_id)
        after = [tuple(r) for r in self.connection.execute(
            "SELECT * FROM claims WHERE id <= ? ORDER BY id", (before[-1][0],))]
        self.assertEqual(before, after)

    async def test_new_collection_keeps_old_version_current_until_analyzed(self):
        run = add_company(self.connection, "acme.test", "Acme Parcel moved offices.\n" * 5)
        text = await self.page("/c/acme.test/overview")
        self.assertIn("newer collection exists", text)
        self.assertIn("Delivers groceries", text)
        fresh = await self.page(f"/c/acme.test/overview?run={run}")
        self.assertIn("Not analyzed yet", fresh)
        self.assertNotIn("Delivers groceries", fresh)


class TestReviews(TwoCompanies):

    def claim_id(self, section="overview:what_it_does"):
        context = research.load(self.connection, "acme.test")
        return next(c["id"] for c in context["claims"] if c["section"] == section)

    async def decide(self, claim_id, decision, **extra):
        return await self.post("/review", {"claim": str(claim_id), "decision": decision,
                                           "back": "/c/acme.test/evidence", **extra})

    async def test_history_records_every_decision(self):
        claim_id = self.claim_id()
        self.assertIn("0</strong><span>Company statements verified by you",
                      await self.page("/research"))
        for decision in ("approve", "approve", "reject", "clear"):
            self.assertEqual((await self.decide(claim_id, decision, note=decision)).status, 303)
        events = research.review_history(self.connection, [claim_id])[claim_id]
        self.assertEqual([(e["previous"], e["decision"]) for e in events],
                         [(None, "approved"), ("approved", "rejected"), ("rejected", None)])
        self.assertIn("Review history (3)", await self.page("/c/acme.test/evidence"))

    async def test_only_user_approval_shows_verified(self):
        context = research.load(self.connection, "acme.test")
        states = {research.verification(c) for c in research.all_statements(context)}
        self.assertNotIn("verified", states)
        claim_id = self.claim_id()
        await self.decide(claim_id, "approve")
        shown = await self.page("/c/acme.test/evidence?status=verified")
        self.assertIn(f'id="claim-{claim_id}"', shown)
        self.assertEqual(shown.count('<article class="claim '), 1)

    async def test_decisions_carry_only_to_identical_statement_and_quotes(self):
        await self.decide(self.claim_id(), "approve")
        await self.decide(self.claim_id("overview:company_name"), "reject")
        second_version(self.connection, self.run_id)
        latest = {c["section"]: c for c in research.load(self.connection, "acme.test")["claims"]}
        self.assertEqual(latest["overview:company_name"]["human_review"], "rejected")
        self.assertIsNone(latest["overview:what_it_does"]["human_review"],
                          "reworded statements need a new review")
        events = research.review_history(
            self.connection, [latest["overview:company_name"]["id"]])
        self.assertIn("identical statement and quotes", list(events.values())[0][0]["note"])

    async def test_same_wording_with_a_different_quote_needs_a_new_review(self):
        await self.decide(self.claim_id(), "approve")
        answer = {"overview": [
            claim("what_it_does", "Delivers groceries to homes in Pune.",
                  "Acme Parcel delivers groceries to homes in Pune")],
            "business_model": [], "products": []}
        service.analyze_run(self.connection, self.run_id, FakeProvider(answer))
        latest = {c["section"]: c for c in research.load(self.connection, "acme.test")["claims"]}
        self.assertEqual(latest["overview:what_it_does"]["statement"],
                         "Delivers groceries to homes in Pune.")
        self.assertIsNone(latest["overview:what_it_does"]["human_review"])

    async def test_decisions_never_cross_companies(self):
        await self.decide(self.claim_id("overview:company_name"), "approve")
        context = research.load(self.connection, "globex.test")
        self.assertTrue(all(c["human_review"] is None for c in context["claims"]))

    async def test_library_labels_owner_filters_and_pages(self):
        text = await self.page("/evidence")
        self.assertIn("Globex Meals", text)
        self.assertIn("Acme Parcel", text)
        only = await self.page("/evidence?company=globex.test")
        self.assertNotIn("Delivers groceries", only)
        found = await self.page("/evidence?q=cooked+dinners")
        self.assertIn("Cooked dinners for offices.", found)
        # One matches in its statement, the other only in its quote.
        self.assertRegex(found, r'role="status">2 of \d+ statements')
        self.assertIn("Globex Meals", found)
        self.assertNotIn("Delivers groceries", found)
        self.assertIn("No statement matches", await self.page("/evidence?q=zzzz"))
        await self.page("/evidence?page=999999")


class TestComparisonAndCharts(TwoCompanies):

    async def test_three_companies_without_winner(self):
        add_company(self.connection, "initech.test", "Initech sells software to teams.\n" * 4)
        text = await self.page("/compare?a=acme.test&b=globex.test&c=initech.test")
        self.assertIn('style="--companies: 3"', text)
        self.assertIn("What is missing, by company", text)
        self.assertIn("has not been analyzed", text)
        for word in ("winner is", "better than", "ranked #"):
            self.assertNotIn(word, text.lower())

    async def test_bad_choices(self):
        for path, message in (("/compare?a=acme.test", "at least two"),
                              ("/compare?a=acme.test&b=acme.test", "different companies"),
                              ("/compare?a=acme.test&b=nope.test", "must be collected")):
            with self.subTest(path=path):
                self.assertIn(message, await self.page(path))
        with self.assertRaises(ValueError):
            compare.compare(self.connection, [research.load(self.connection, "acme.test")])

    async def test_chart_numbers_match_the_database(self):
        context = research.load(self.connection, "acme.test")
        chart = charts.verification_status(context)
        self.assertEqual(sum(r[1] for r in chart["rows"]),
                         len(research.all_statements(context)))
        text = await self.page("/c/acme.test/overview")
        self.assertEqual(text.count('<a class="sq '), len(research.all_statements(context)))

    async def test_insufficient_data_is_explained_not_drawn(self):
        add_company(self.connection, "initech.test", "Initech sells software to teams.\n" * 4)
        context = research.load(self.connection, "initech.test")
        for chart in (charts.verification_status(context), charts.coverage(context),
                      charts.page_types([])):
            self.assertNotIn("figure", chart)
            self.assertTrue(chart["unavailable"])
        text = await self.page("/c/initech.test/overview")
        self.assertIn("Chart not shown", text)
        self.assertIn("Nothing to map", text)
        business = await self.page("/c/acme.test/business")
        self.assertIn("No revenue chart", business)
        self.assertIn("Business model map", business)

    async def test_product_map_and_competitor_profile(self):
        self.assertIn("Product research map", await self.page("/c/acme.test/products"))
        await self.post("/c/acme.test/competitors",
                        {"run": str(self.run_id), "name": "Globex", "url": "globex.test"})
        text = await self.page("/c/acme.test/competitors")
        self.assertIn("Competitor profile", text)
        self.assertIn("From that company", text)


class TestReports(TwoCompanies):

    async def test_report_has_only_analyzed_sections_and_lists_limits(self):
        report = await self.page("/export/acme.test.html")
        for expected in ('class="cover"', "Executive summary", "Company overview",
                         "Products and services", "Business model", "Evidence and sources",
                         "Limitations", "Research date", "counter(page)",
                         "SWOT analysis: not analyzed yet", "Unverified"):
            self.assertIn(expected, report)
        for absent in ("<h2>SWOT analysis</h2>", "<h2>Company comparison</h2>",
                       "<h2>Competitor intelligence</h2>", "<h2>Revenue streams</h2>",
                       "<script"):
            self.assertNotIn(absent, report)

    async def test_confirmed_competitor_adds_comparison(self):
        await self.post("/c/acme.test/competitors",
                        {"run": str(self.run_id), "name": "Globex", "url": "globex.test"})
        report = await self.page("/export/acme.test.html")
        self.assertIn("Unconfirmed candidate", report)
        self.assertNotIn("<h2>Company comparison</h2>", report)
        await self.post("/c/acme.test/competitors/status",
                        {"name": "Globex", "action": "confirm"})
        report = await self.page("/export/acme.test.html")
        self.assertIn("<h2>Company comparison</h2>", report)
        self.assertIn("No company is ranked", report)

    async def test_rejected_statements_leave_the_report(self):
        context = research.load(self.connection, "acme.test")
        target = next(c for c in context["claims"] if c["section"] == "business:channels")
        service.review_claim(self.connection, target["id"], False)
        report = await self.page("/export/acme.test.html")
        self.assertNotIn("<h2>Business model</h2>", report)
        self.assertIn("1 statement(s) you rejected are left out", report)

    async def test_versioned_exports_and_csv_datasets(self):
        second_version(self.connection, self.run_id)
        old = self.version_ids()[0]
        self.built = 0
        response = await self.client.get(f"/export/acme.test.json?version={old}")
        self.assertIn("-v1.json", response.headers["Content-Disposition"])
        data = json.loads(await response.text())
        self.assertIn("Delivers groceries to homes in Pune.", json.dumps(data))
        self.assertEqual(len(data["datasets"]["research_versions"]), 2)
        archive = zipfile.ZipFile(io.BytesIO(await (
            await self.client.get("/export/acme.test.csv.zip")).read()))
        for name in ("research_versions.csv", "review_history.csv"):
            self.assertIn(name, archive.namelist())
        rows = list(csv.DictReader(io.StringIO(
            archive.read("research_versions.csv").decode())))
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.built, 0)

    async def test_print_workflow_opens_inline_and_never_repeats_labels(self):
        response = await self.client.get("/export/acme.test.html?print=1")
        self.assertTrue(response.headers["Content-Disposition"].startswith("inline"))
        text = await response.text()
        self.assertIn("@page { size: A4", text)
        self.assertNotIn("Needs review · Needs review", text)

    async def test_unanalyzed_company_report(self):
        add_company(self.connection, "initech.test", "Initech sells software to teams.\n" * 4)
        report = await self.page("/export/initech.test.html")
        self.assertIn("This company has not been analyzed", report)
        self.assertNotIn("<h2>Company overview</h2>", report)


class TestPromptFields(unittest.TestCase):

    def test_older_versions_report_new_fields_as_not_analyzed(self):
        self.assertNotIn("category", research.asked_fields("phase6-profile-1")["product"])
        self.assertIn("category", research.asked_fields("phase8-profile-1")["product"])
        self.assertEqual(research.asked_fields("phase3")["business"], set())


if __name__ == "__main__":
    unittest.main()
