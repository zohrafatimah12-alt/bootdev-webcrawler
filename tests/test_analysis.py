"""Evidence checks and the analysis pipeline, using a fake provider.

All company text here is invented test data for a made-up company.
"""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bizlens import analyze, db
from bizlens.analysis import prompts, service, store
from bizlens.analysis.evidence import find_excerpt, shows_price, statement_problem
from bizlens.analysis.provider import ProviderError, ProviderResult, QuotaExceededError
from bizlens.collector import CrawlResult, PageRecord
from bizlens.config import Settings

HOME = ("Acme Parcel delivers groceries to homes in Pune.\n"
        "We serve over 110 million orders.\n"
        "Acme Express brings parcels within 30 minutes for busy families.\n"
        "Acme Express costs ₹49 per delivery.\n"
        "Contact help@acme.test or +91 98765 43210\n"
        "Fresh food\nFast riders")
EXTRA = "Acme Parcel opened a new warehouse for fresh groceries last spring.\n" * 3


def page(url, text, page_type="home", source_type="company_website"):
    return PageRecord(
        url=url, key=url, page_type=page_type, depth=0, source_type=source_type,
        accessed_at="2026-01-01T00:00:00+00:00", title="Acme Parcel", meta_description="",
        heading="", first_paragraph="", text=text, text_truncated=False,
        content_hash=url, json_ld=[], outgoing_links=[], image_urls=[])


def database(path=":memory:"):
    connection = db.connect(path)
    result = CrawlResult(
        requested_url="https://acme.test", resolved_url="https://acme.test/",
        domain="acme.test", status="completed", finished_at="2026-01-01T00:00:01+00:00",
        pages=[page("https://acme.test/", HOME),
               page("https://ir.acme.test/", EXTRA, "investors", "user_provided")])
    return connection, db.save_crawl(connection, result)


def claim(field, statement, quote, kind="fact", ref="S1"):
    return {"field": field, "statement": statement, "kind": kind,
            "evidence": [{"source_id": ref, "quote": quote}]}


GOOD_ANSWER = {
    "overview": [
        claim("company_name", "Acme Parcel", "Acme Parcel delivers groceries"),
        claim("what_it_does", "Delivers groceries to homes in Pune.",
              "delivers groceries to homes in Pune"),
    ],
    "products": [{"name": "Acme Express", "claims": [
        claim("description", "Brings parcels within 30 minutes.",
              "Acme Express brings parcels within 30 minutes"),
        claim("pricing", "Costs ₹49 per delivery.", "Acme Express costs ₹49 per delivery"),
    ]}],
}


class FakeProvider:
    name, model = "fake", "fake-model"

    def __init__(self, response):
        self.response = response
        self.calls = []

    def generate_json(self, system, prompt, schema):
        self.calls.append(prompt)
        if isinstance(self.response, Exception):
            raise self.response
        return ProviderResult(self.response, json.dumps(self.response), {"total_token_count": 7})


class TestExcerpts(unittest.TestCase):

    def test_returns_the_pages_own_wording(self):
        text = "We  deliver “Fresh” food – daily."
        self.assertEqual(find_excerpt(text, 'we deliver "fresh" food - daily'),
                         "We  deliver “Fresh” food – daily")

    def test_altered_or_invented_quotes_are_rejected(self):
        for quote in (
            "Acme Parcel delivers medicine to homes",       # changed word
            "We serve over 120 million orders",             # changed figure
            "Acme Parcel ... homes in Pune",                # shortened
            "10 million orders",                            # inside "110 million"
            "Fresh food Fast riders",                       # stitched blocks
            "Pune.",                                        # too short
            "",
        ):
            with self.subTest(quote=quote):
                self.assertIsNone(find_excerpt(HOME, quote))

    def test_decimal_cannot_be_cut_in_half(self):
        self.assertIsNone(find_excerpt("Revenue was 12.5 million", "5 million"))
        self.assertIsNone(find_excerpt("The plan costs 9.99 monthly", "The plan costs 9"))


class TestStatements(unittest.TestCase):
    QUOTE = "Acme Express brings parcels within 30 minutes"

    def problem(self, statement):
        return statement_problem(statement, [self.QUOTE], HOME)

    def test_supported_statement_passes(self):
        self.assertIsNone(self.problem("Parcels arrive within 30 minutes."))

    def test_invented_details_are_rejected(self):
        for statement, reason in (
            ("Parcels arrive within 10 minutes.", "figure"),
            ("It delivers millions of parcels, over a million daily.", "quantity"),
            ("Parcels cost $ extra.", "currency"),
            ("Parcels move faster than at Zomato.", "name"),
            ("It has an office in London for parcels.", "name"),
            ("Great culture and kind staff.", "no key words"),
        ):
            with self.subTest(statement=statement):
                self.assertIn(reason, self.problem(statement))


class TestPrices(unittest.TestCase):

    def test_a_bare_number_is_not_a_price(self):
        for excerpt in ("Delivery within 30 minutes", "Serving 500 cities since 2014",
                        "Affordable pricing for everyone"):
            with self.subTest(excerpt=excerpt):
                self.assertFalse(shows_price(excerpt))
        for excerpt in ("Plans start at $9 a month", "Only ₹49 per order",
                        "The monthly fee is 12", "The starter plan is free"):
            with self.subTest(excerpt=excerpt):
                self.assertTrue(shows_price(excerpt))


class TestPrompt(unittest.TestCase):

    def test_contacts_are_removed_but_figures_stay(self):
        sent = prompts.redact_contacts(
            "Mail a.b@x.co.in, call +91 98765 43210 or 080-123-4567. Revenue 1,000,000,000 in 2025.")
        for secret in ("a.b@x.co.in", "98765", "123-4567"):
            self.assertNotIn(secret, sent)
        self.assertIn("1,000,000,000 in 2025", sent)

    def test_pages_about_individuals_are_not_sent(self):
        rows = [{"url": f"https://a.test/{path}", "page_type": "other", "depth": 1,
                 "title": "t", "text": "Readable page text. " * 10, "source_id": 1,
                 "source_type": "company_website"}
                for path in ("teachers/someone", "reviews", "about/team", "courses/teams")]
        self.assertEqual([p.url for p in prompts.select_pages(rows)],
                         ["https://a.test/courses/teams"])

    def test_page_selection_respects_budget_and_skips_legal(self):
        rows = [{"url": f"u{i}", "page_type": kind, "depth": 0, "title": "t",
                 "text": "\n".join(["Shared menu line"] + [f"{kind} {i} line {n}" * 3
                                                           for n in range(400)]),
                 "source_id": i, "source_type": "company_website"}
                for i, kind in enumerate(["legal", "other", "products", "home", "about", "blog"])]
        pages = prompts.select_pages(rows, max_total=20_000)
        self.assertEqual([p.page_type for p in pages], ["home", "about", "products"])
        self.assertLessEqual(sum(len(p.sent_text) for p in pages), 20_000)
        self.assertEqual(sum("Shared menu line" in p.sent_text for p in pages), 1)


class TestPipeline(unittest.TestCase):

    def setUp(self):
        self.connection, self.run_id = database()
        self.addCleanup(self.connection.close)

    def rows(self, sql):
        return [tuple(r) for r in self.connection.execute(sql)]

    def test_good_answer_is_verified_and_saved_with_sources(self):
        provider = FakeProvider(GOOD_ANSWER)
        report = service.analyze_run(self.connection, self.run_id, provider)
        self.assertEqual(len(provider.calls), 1)
        self.assertNotIn("help@acme.test", provider.calls[0])
        self.assertNotIn("98765", provider.calls[0])
        self.assertEqual((report.accepted, report.rejected), (4, []))
        self.assertEqual({c.label for c in report.claims()}, {"company_stated", "not_found"})
        self.assertEqual(self.rows("SELECT name FROM companies"), [("Acme Parcel",)])
        self.assertEqual(
            self.rows("SELECT name, price, price_currency, price_unit, users FROM products"),
            [("Acme Express", "Acme Express costs ₹49 per delivery", "INR", None, None)])
        unsupported = self.rows(
            "SELECT c.id FROM claims c LEFT JOIN claim_evidence e ON e.claim_id = c.id "
            "WHERE c.label NOT IN ('not_found', 'not_verified') AND e.id IS NULL")
        self.assertEqual(unsupported, [])

    def test_inventions_are_rejected_and_never_saved_as_claims(self):
        bad = {
            "overview": [
                *GOOD_ANSWER["overview"],
                claim("industry", "Annual revenue is 900 crore.", "We serve over 110 million orders"),
                claim("value_proposition", "It is cheaper than Zepto for groceries.",
                      "delivers groceries to homes in Pune", "interpretation"),
                claim("target_customers", "It serves busy families.",
                      "We love busy families everywhere"),            # invented quote
                claim("problems_solved", "It helps busy families get parcels.",
                      "parcels within 30 minutes for busy families", ref="S99"),
                claim("geographic_presence", "It likely serves homes across Pune.",
                      "delivers groceries to homes in Pune", "interpretation"),
                claim("company_name", "Globex", "Acme Parcel delivers groceries"),
                {"field": "industry", "statement": "No evidence.", "kind": "fact", "evidence": []},
                "garbage",
            ],
            "products": [
                {"name": "Acme Drones", "claims": [claim(
                    "description", "It delivers groceries.", "delivers groceries to homes")]},
                {"name": "Acme Express", "claims": [claim(
                    "pricing", "It is affordable for families.",
                    "parcels within 30 minutes for busy families")]},
            ],
        }
        report = service.analyze_run(self.connection, self.run_id, FakeProvider(bad))
        self.assertEqual(report.accepted, 2)
        self.assertEqual(report.products, [])
        saved = " ".join(r[0] for r in self.rows("SELECT statement FROM claims"))
        for invented in ("crore", "Zepto", "busy", "likely", "Globex", "Drones", "affordable"):
            self.assertNotIn(invented, saved)
        self.assertGreaterEqual(len(report.rejected), 8)
        statuses = dict(self.rows("SELECT section, label FROM claims"))
        self.assertEqual(statuses["overview:geographic_presence"], "not_verified")
        proposed = self.rows("SELECT proposed FROM rejected_items WHERE statement LIKE '%crore%'")
        self.assertIn("110 million orders", proposed[0][0])

    def test_user_provided_pages_are_not_called_company_stated(self):
        refs = {p.page_type: p.ref for p in service.load_pages(self.connection, self.run_id)}
        answer = {"overview": [claim(
            "what_it_does", "Opened a new warehouse for fresh groceries.",
            "opened a new warehouse for fresh groceries", ref=refs["investors"])],
            "products": []}
        report = service.analyze_run(self.connection, self.run_id, FakeProvider(answer))
        self.assertEqual(report.overview[0].label, "source_stated")

    def test_history_is_kept_and_failures_leave_results_current(self):
        service.analyze_run(self.connection, self.run_id, FakeProvider(GOOD_ANSWER))
        first = store.latest(self.connection, self.run_id, "profile")["id"]
        service.analyze_run(self.connection, self.run_id, FakeProvider(GOOD_ANSWER))
        second = store.latest(self.connection, self.run_id, "profile")["id"]
        self.assertNotEqual(first, second)
        self.assertEqual(len(store.load_claims(self.connection, first)),
                         len(store.load_claims(self.connection, second)))
        limit = QuotaExceededError("limit reached")
        for response in (limit, {"overview": [], "business_model": [], "products": []}):
            with self.assertRaises(ProviderError):
                service.analyze_run(self.connection, self.run_id, FakeProvider(response))
        self.assertEqual(store.latest(self.connection, self.run_id, "profile")["id"], second)
        self.assertEqual(
            [r[0] for r in self.rows("SELECT status FROM analyses ORDER BY id")],
            ["saved", "saved", "failed", "no_accepted"])
        saved = self.connection.execute("SELECT * FROM analyses WHERE id = ?", (second,)).fetchone()
        self.assertIn("Acme Parcel delivers groceries", saved["request_prompt"])
        self.assertEqual(json.loads(saved["response_text"]), GOOD_ANSWER)
        self.assertEqual(json.loads(saved["usage"]), {"total_token_count": 7})

    def test_no_usable_pages_means_no_request(self):
        provider = FakeProvider(GOOD_ANSWER)
        with self.assertRaises(ProviderError):
            service.analyze_run(self.connection, 999, provider)
        self.assertEqual(provider.calls, [])


class TestCommandLine(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "t.db")
        database(self.path)[0].close()

    def run_cli(self, *args, settings=Settings(), provider=None):
        output = io.StringIO()
        build = mock.patch.object(analyze, "GeminiProvider", return_value=provider)
        with mock.patch.object(analyze, "load_settings", return_value=settings), \
                build as constructed, contextlib.redirect_stdout(output):
            code = analyze.main(["--db", self.path, *args])
        return code, output.getvalue(), constructed

    def test_preview_is_the_default_and_never_builds_a_client(self):
        ready = Settings(gemini_api_key="secret-key", free_tier_confirmed=True)
        code, output, constructed = self.run_cli("--show-payload", settings=ready)
        self.assertEqual(code, 0)
        self.assertIn("nothing was sent", output)
        self.assertNotIn("secret-key", output)
        constructed.assert_not_called()

    def test_live_requires_key_and_billing_confirmation(self):
        for settings, expected in ((Settings(), "GEMINI_API_KEY"),
                                   (Settings(gemini_api_key="k"), "billing is OFF")):
            code, output, constructed = self.run_cli("--live", settings=settings)
            self.assertEqual(code, 2)
            self.assertIn(expected, output)
            constructed.assert_not_called()

    def test_paid_model_in_settings_is_refused(self):
        code, output, constructed = self.run_cli(
            settings=Settings(gemini_model="gemini-4-carbon"))
        self.assertEqual(code, 2)
        constructed.assert_not_called()

    def test_quota_message_and_exit_code(self):
        ready = Settings(gemini_api_key="k", free_tier_confirmed=True)
        provider = FakeProvider(QuotaExceededError("Gemini free-tier limit reached."))
        code, output, _ = self.run_cli("--live", settings=ready, provider=provider)
        self.assertEqual((code, len(provider.calls)), (3, 1))
        self.assertIn("STOPPED: Gemini free-tier limit reached.", output)


if __name__ == "__main__":
    unittest.main()
