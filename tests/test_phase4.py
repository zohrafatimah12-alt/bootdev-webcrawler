"""Phase 4: wording screen, business model, SWOT, competitors, upgrade and CLI.

Company text is invented, except `AUDIT_CASES`: the five statements and quotes
that the audit of the first live report found to be under-supported.
"""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bizlens import analyze, competitors as competitors_cli, db
from bizlens.analysis import competitors, profile, prompts, service, store, swot
from bizlens.analysis.evidence import (
    billing_period, find_excerpt, price_currency, shows_earning, shows_price, support_gaps)
from bizlens.analysis.provider import ProviderError
from bizlens.config import Settings
from tests.test_analysis import GOOD_ANSWER, FakeProvider, claim, database

AUDIT_CASES = {
    "target customers": (
        "The target customers include individual learners looking to learn to code or "
        "transition careers, businesses and organizations upskilling software or IT teams, "
        "and schools and universities teaching introductory programming courses.",
        ["Whether you're upskilling developers or training IT staff, we have a curriculum "
         "designed for your needs.",
         "Our computer-science curriculum is the perfect fit for introductory programming "
         "courses for middle, high school, and college students"], ""),
    "problems solved": (
        "The platform helps learners avoid tutorial hell, stay motivated through game "
        "mechanics, and acquire job-ready backend and data skills without paying for "
        "expensive university degrees or traditional bootcamps.",
        ["We're not a $10,000 bootcamp. We're not a $50,000 university degree. We are a "
         "self-paced, gamified online learning platform for learning back-end web "
         "development and computer science."], ""),
    "value proposition": (
        "Boot.dev offers an immersive, game-like curriculum centered on writing actual code "
        "in the browser for a fraction of the cost of traditional college, backed by "
        "interactive coding environments and a Socratic AI mentor.",
        ["Welcome to the most captivating, finger-flying, addictive way to master "
         "career-forging skills",
         "Students write real code in the browser. Every lesson includes automated tests "
         "that provide instant feedback, so students learn by doing, not just reading."], ""),
    "python description": (
        "A beginner Python course covering functions, loops, data structures, debugging, "
        "and problem-solving through hands-on browser coding exercises.",
        ["Learn Python from scratch with hands-on lessons covering functions, loops, data "
         "structures, debugging, and problem solving."], "Learn Python for Beginners"),
    "membership description": (
        "A paid subscription providing full access to all game mechanics, interactive "
        "features, hands-on challenges, instructor solutions, and courses.",
        ["Get full access to all game mechanics, interactive features and hands-on "
         "challenges for one low price"], "Boot.dev Membership"),
}


class TestReviewCards(unittest.TestCase):

    def test_rating_cards_are_removed_even_without_first_person(self):
        lines = ["Course reviews", "(5/5)", "Asha Rao", "Pune, India", "This course is so cool",
                 "(5/5)", "Lee Park", "Chile", "Great pacing", "Plans cost $9 a month"]
        marked = prompts.testimonial_lines(lines)
        self.assertEqual([x for i, x in enumerate(lines) if i not in marked],
                         ["Course reviews", "Plans cost $9 a month"])


class TestWordingScreen(unittest.TestCase):

    def test_all_five_audit_cases_are_flagged(self):
        expected = {"target customers": "individual", "problems solved": "tutorial",
                    "value proposition": "socratic", "python description": "browser",
                    "membership description": "instructor"}
        for name, (statement, quotes, subject) in AUDIT_CASES.items():
            with self.subTest(case=name):
                self.assertIn(expected[name], support_gaps(statement, quotes, subject))

    def test_close_wording_passes(self):
        self.assertEqual(support_gaps(
            "Designed for complete beginners who do not need prior programming experience.",
            ["This course is built for complete beginners, so you don't need any prior "
             "programming experience."], ""), [])

    def test_added_or_dropped_negation_is_flagged(self):
        self.assertIn("(negation differs)",
                      support_gaps("It is a bootcamp.", ["It is not a bootcamp."]))
        self.assertIn("(negation differs)",
                      support_gaps("It is not free.", ["It is free."]))


class TestShortQuotesAndPrices(unittest.TestCase):

    def test_short_price_and_statistic_lines_can_be_quoted(self):
        text = "₹666/ month\n30 Hours\n$9/mo\nPune.\nin 2020"
        for quote in ("₹666/ month", "30 Hours", "$9/mo"):
            with self.subTest(quote=quote):
                self.assertEqual(find_excerpt(text, quote), quote)
        for quote in ("Pune.", "666", "₹999/ month"):
            with self.subTest(quote=quote):
                self.assertIsNone(find_excerpt(text, quote))

    def test_price_details_come_from_the_quote(self):
        self.assertEqual((price_currency("₹666/ month"), billing_period("₹666/ month")),
                         ("INR", "month"))
        self.assertEqual(billing_period("₹7999 / year, billed yearly"), "year")
        self.assertEqual(price_currency("$10 a month"), "$")
        self.assertIsNone(billing_period("$5 monthly or $50 yearly"))

    def test_salaries_are_neither_prices_nor_revenue(self):
        line = "Developers earn over $100,000 per year"
        self.assertFalse(shows_price(line))
        self.assertFalse(shows_earning(line))
        self.assertFalse(shows_earning("Start learning for free"))
        self.assertTrue(shows_earning("Choose a monthly subscription"))
        self.assertTrue(shows_earning("₹666/ month"))


SHOP = ("Acme Parcel delivers groceries to homes in Pune.\n"
        "Customers pay a delivery fee on every order.\n"
        "Orders arrive through the Acme Parcel mobile app.\n"
        "Our riders collect food from partner stores.\n"
        "Unlike QuickCart, we deliver at night.\n"
        "Developers earn over $100,000 per year\n"
        "Priya Sharma\nMumbai, India\n"
        "I love how my groceries arrive across Delhi every week.")


def shop_pages():
    rows = [{"url": "https://acme.test/", "page_type": "home", "depth": 0, "title": "Acme Parcel",
             "text": SHOP, "source_id": 1, "source_type": "company_website"}]
    return prompts.select_pages(rows)


def verified(section, *claims):
    answer = {"overview": [], "business_model": [], "products": [], section: list(claims)}
    return profile.verify(answer, shop_pages(), "Acme Parcel")


class TestBusinessModel(unittest.TestCase):

    def only(self, report):
        return [c for c in report.business if c.label not in ("not_found", "not_verified")]

    def test_revenue_stream_needs_evidence_of_payment(self):
        good = verified("business_model", claim(
            "revenue_stream", "Customers pay a delivery fee on every order.",
            "Customers pay a delivery fee on every order"))
        self.assertEqual(self.only(good)[0].label, "company_stated")
        for bad in (
            claim("revenue_stream", "Delivers groceries to homes.", "delivers groceries to homes"),
            claim("revenue_stream", "Developers earn $100,000 per year.",
                  "Developers earn over $100,000 per year"),
            claim("revenue_stream", "The main revenue is the delivery fee.",
                  "Customers pay a delivery fee on every order"),
            claim("revenue_stream", "Customers pay a delivery fee.",
                  "Customers pay a delivery fee", "interpretation"),
            claim("partners", "Partner stores supply food.",
                  "riders collect food from partner stores", "interpretation"),
        ):
            with self.subTest(statement=bad["statement"]):
                self.assertEqual(self.only(verified("business_model", bad)), [])

    def test_unstated_cost_drivers_are_hypotheses_with_hedged_wording(self):
        quote = "riders collect food from partner stores"
        report = verified("business_model", claim(
            "cost_driver", "Paying riders may be a cost.", quote, "hypothesis"))
        self.assertEqual(self.only(report)[0].label, "hypothesis")
        report = verified("business_model", claim(
            "cost_driver", "Paying riders is the cost.", quote, "interpretation"))
        self.assertEqual(self.only(report), [])
        missing = {c.section: c.label for c in report.business}
        self.assertEqual(missing["business:cost_driver"], "not_verified")
        self.assertEqual(missing["business:suppliers"], "not_found")

    def test_testimonials_are_not_sent_or_accepted(self):
        sent = shop_pages()[0].sent_text
        for private in ("Priya", "Mumbai", "I love"):
            self.assertNotIn(private, sent)
        self.assertIn("Unlike QuickCart", sent)
        report = verified("overview", claim(
            "geographic_presence", "Groceries arrive across Delhi.",
            "my groceries arrive across Delhi every week"))
        self.assertIn("testimonial", report.rejected[0]["reason"])


def profile_database():
    connection, run_id = database()
    answer = {"overview": GOOD_ANSWER["overview"], "business_model": [
        claim("channels", "Brings parcels within 30 minutes.",
              "brings parcels within 30 minutes"),
        claim("customer_group", "Wealthy busy families order daily.", "for busy families"),
    ], "products": GOOD_ANSWER["products"]}
    service.analyze_run(connection, run_id, FakeProvider(answer))
    return connection, run_id


class TestSwot(unittest.TestCase):

    def setUp(self):
        self.connection, self.run_id = profile_database()
        self.addCleanup(self.connection.close)
        self.base = store.latest(self.connection, self.run_id, "profile")["id"]
        self.claims = store.load_claims(self.connection, self.base)
        self.ids = {c["section"]: c["id"] for c in self.claims}

    def item(self, quadrant, statement, section="product:Acme Express:description",
             kind="hypothesis", basis=None):
        return {"quadrant": quadrant, "statement": statement, "kind": kind,
                "basis": [self.ids[section]] if basis is None else basis}

    def test_only_reviewed_claims_are_sent(self):
        flagged = next(c for c in self.claims if c["label"] == "needs_review")
        self.assertNotIn(flagged["id"], swot.usable_claims(self.claims))
        _, _, request = service.swot_request(self.connection, self.run_id)
        self.assertNotIn("Wealthy", request[1])
        service.review_claim(self.connection, flagged["id"], True)
        self.assertIn("Wealthy", service.swot_request(self.connection, self.run_id)[2][1])

    def test_labels_links_and_rejections(self):
        answer = {"items": [
            self.item("strengths", "The quick parcels are a selling point.", kind="interpretation"),
            self.item("weaknesses", "The promise of parcels within 30 minutes may be costly.",
                      kind="interpretation"),
            self.item("threats", "The parcels are slow."),                   # not hedged
            self.item("threats", "Zepto may deliver parcels faster."),       # name first
            self.item("threats", "A rival such as Zepto may deliver parcels faster."),
            self.item("opportunities", "The parcels may reach 500 cities."), # new figure
            self.item("opportunities", "The parcels may expand.", basis=[]),
            self.item("opportunities", "The parcels may expand.", basis=[999999]),
        ]}
        report = service.analyze_swot(self.connection, self.run_id, FakeProvider(answer))
        self.assertEqual([(c.section, c.label) for c in report.swot],
                         [("swot:strengths", "interpretation"),
                          ("swot:weaknesses", "hypothesis")])
        self.assertEqual(len(report.rejected), 6)
        reasons = " ".join(r["reason"] for r in report.rejected)
        for expected in ("start with", "name not found", "possibility", "figure", "reviewed claims"):
            self.assertIn(expected, reasons)
        latest = store.latest(self.connection, self.run_id, "swot")
        self.assertEqual(latest["based_on_id"], self.base)
        for saved in store.load_claims(self.connection, latest["id"]):
            self.assertEqual(saved["basis"], [self.ids["product:Acme Express:description"]])
        self.assertEqual(store.latest(self.connection, self.run_id, "profile")["id"], self.base)

    def test_too_few_claims_means_no_request(self):
        with self.connection:
            self.connection.execute("UPDATE claims SET label = 'needs_review'")
        provider = FakeProvider({"items": []})
        with self.assertRaises(ProviderError):
            service.analyze_swot(self.connection, self.run_id, provider)
        self.assertEqual(provider.calls, [])

    def test_only_the_user_verifies_and_placeholders_cannot_be_reviewed(self):
        self.assertTrue(all(c["human_review"] is None for c in self.claims),
                        "no AI-written claim may start out verified")
        for claim_id in (self.ids["overview:geographic_presence"], 999999):
            with self.subTest(claim=claim_id), self.assertRaises(ProviderError):
                service.review_claim(self.connection, claim_id, True)
        service.review_claim(self.connection, self.ids["overview:what_it_does"], True)


class TestCompetitors(unittest.TestCase):

    def setUp(self):
        self.connection, self.run_id = database()
        self.addCleanup(self.connection.close)
        with self.connection:
            self.connection.execute("UPDATE pages SET text = ? WHERE page_type = 'home'", (SHOP,))

    def test_leads_are_quoted_lines_and_names_must_come_from_them(self):
        leads = competitors.find_leads(self.connection, self.run_id)
        self.assertEqual([x["excerpt"] for x in leads], ["Unlike QuickCart, we deliver at night."])
        with self.assertRaises(ProviderError):
            competitors.add(self.connection, "acme.test", "Zepto", lead=leads[0])
        competitors.add(self.connection, "acme.test", "QuickCart", lead=leads[0])
        row = competitors.listing(self.connection, "acme.test")[0]
        self.assertEqual((row["status"], row["origin"], row["excerpt"]),
                         ("hypothesis", "source_lead", leads[0]["excerpt"]))

    def test_manual_entry_confirm_and_unsafe_address(self):
        competitors.add(self.connection, "acme.test", "Other Shop", "other-shop.com")
        row = competitors.listing(self.connection, "acme.test")[0]
        self.assertEqual((row["status"], row["origin"], row["collected"]),
                         ("hypothesis", "user", False))
        competitors.change(self.connection, "acme.test", "Other Shop", "confirm")
        self.assertEqual(competitors.listing(self.connection, "acme.test")[0]["status"],
                         "user_confirmed")
        for name, url in (("Bad", "http://127.0.0.1"), ("Other Shop", None)):
            with self.subTest(name=name), self.assertRaises(ProviderError):
                competitors.add(self.connection, "acme.test", name, url)


def version_2_database(path: Path):
    """A Phase 3 database with one saved report, built from the frozen schema."""
    old = sqlite3.connect(path)
    old.executescript(Path(__file__).with_name("fixtures").joinpath("schema_v2.sql").read_text())
    report = {"overview": [], "products": [], "rejected": [
        {"section": "overview:geographic_presence", "statement": "Everywhere.", "reason": "r"}]}
    old.executescript("""
        INSERT INTO companies VALUES (1, 'acme.test', 'Acme', 'https://acme.test', 't');
        INSERT INTO crawl_runs VALUES (1, 1, 'u', 'u', 'completed', 't', 't', '[]');
        INSERT INTO sources VALUES (1, 1, 'https://acme.test/', 'Home', 'company_website', '2026-01-01');
        INSERT INTO claims VALUES (1, 1, 'overview:company_name', 'Acme', 'company_stated');
        INSERT INTO claims VALUES (2, 1, 'overview:what_it_does',
            'Delivers groceries with drones.', 'company_stated');
        INSERT INTO claims VALUES (3, 1, 'overview:geographic_presence', 'Not found.', 'not_found');
        INSERT INTO claims VALUES (4, 1, 'product:Acme Box:description',
            'Delivers groceries.', 'company_stated');
        INSERT INTO claim_evidence VALUES (1, 1, 1, 'Acme delivers');
        INSERT INTO claim_evidence VALUES (2, 2, 1, 'delivers groceries');
        INSERT INTO claim_evidence VALUES (3, 4, 1, 'delivers groceries');
        INSERT INTO products (id, crawl_run_id, name, claim_id) VALUES (1, 1, 'Acme Box', 4);
    """)
    old.execute("INSERT INTO reports VALUES (1, 1, 't', 'gemini:test', ?)", (json.dumps(report),))
    old.commit()
    old.close()
    return json.dumps(report)


class TestUpgradeAndRecheck(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "old.db"
        self.original = version_2_database(self.path)

    def test_upgrade_backs_up_and_keeps_every_record(self):
        connection = db.connect(self.path)
        self.addCleanup(connection.close)
        one = lambda sql: [tuple(r) for r in connection.execute(sql)]
        self.assertEqual(one("PRAGMA user_version"), [(db.SCHEMA_VERSION,)])
        self.assertEqual(one("PRAGMA foreign_key_check"), [])
        self.assertEqual(one("SELECT COUNT(*) FROM claim_evidence"), [(3,)])
        self.assertEqual(one("SELECT content FROM reports"), [(self.original,)])
        self.assertEqual(one("SELECT DISTINCT analysis_id FROM claims"), [(1,)])
        self.assertEqual(one("SELECT claim_id, analysis_id FROM products"), [(4, 1)])
        self.assertEqual(one("SELECT COUNT(*) FROM rejected_items"), [(1,)])
        (copy,) = (self.folder / "backups").glob("old-v2-*.db")
        backup = sqlite3.connect(copy)
        self.addCleanup(backup.close)
        self.assertEqual(backup.execute("PRAGMA user_version").fetchone(), (2,))
        self.assertEqual(backup.execute("SELECT COUNT(*) FROM claims").fetchone(), (4,))
        db.connect(self.path).close()
        self.assertEqual(len(list((self.folder / "backups").iterdir())), 1)

    def test_failed_upgrade_changes_nothing(self):
        broken = sqlite3.connect(self.path)
        broken.execute("UPDATE reports SET content = 'not json'")
        broken.commit()
        broken.close()
        with self.assertRaises(ValueError):
            db.connect(self.path)
        check = sqlite3.connect(self.path)
        self.addCleanup(check.close)
        self.assertEqual(check.execute("PRAGMA user_version").fetchone(), (2,))
        self.assertEqual(check.execute("SELECT COUNT(*) FROM claims").fetchone(), (4,))
        self.assertIsNone(check.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'analyses'").fetchone())

    def test_recheck_flags_without_editing_the_original(self):
        connection = db.connect(self.path)
        self.addCleanup(connection.close)
        _, flagged = service.recheck(connection, 1)
        self.assertEqual([c.section for c in flagged], ["overview:what_it_does"])
        original = {c["section"]: c["label"] for c in store.load_claims(connection, 1)}
        self.assertEqual(original["overview:what_it_does"], "company_stated")
        new_id = store.latest(connection, 1, "profile")["id"]
        new = {c["section"]: c["label"] for c in store.load_claims(connection, new_id)}
        self.assertEqual(new["overview:what_it_does"], "needs_review")
        self.assertEqual(new["overview:geographic_presence"], "not_verified")
        self.assertEqual(new["product:Acme Box:description"], "company_stated")
        with self.assertRaises(ProviderError):
            service.recheck(connection, 1)


class TestCommandLine(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "t.db")
        connection, run_id = database(self.path)
        service.analyze_run(connection, run_id, FakeProvider(GOOD_ANSWER))
        connection.close()

    def run_cli(self, module, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = module.main([*args, "--db", self.path])
        return code, output.getvalue()

    def test_viewing_never_reads_the_key_or_builds_a_client(self):
        forbidden = mock.Mock(side_effect=AssertionError("must not be called"))
        with mock.patch.object(analyze, "load_settings", forbidden), \
                mock.patch.object(analyze, "GeminiProvider", forbidden):
            code, shown = self.run_cli(analyze, "--show")
            self.assertEqual(code, 0)
            self.assertIn("Acme Express brings parcels within 30 minutes", shown)
            self.assertIn("SWOT: not analyzed yet", shown)
            self.assertEqual(self.run_cli(analyze, "--history")[0], 0)
            self.assertEqual(self.run_cli(analyze, "--recheck")[0], 0)

    def test_swot_preview_sends_nothing(self):
        with mock.patch.object(analyze, "load_settings", return_value=Settings()), \
                mock.patch.object(analyze, "GeminiProvider") as built:
            code, output = self.run_cli(analyze, "--swot")
        self.assertEqual(code, 0)
        self.assertIn("nothing was sent", output)
        built.assert_not_called()

    def test_competitor_commands(self):
        args = ("--company", "acme.test")
        self.assertEqual(self.run_cli(competitors_cli, "leads", *args)[0], 0)
        code, output = self.run_cli(
            competitors_cli, "add", *args, "--name", "Other", "--url", "other-shop.com")
        self.assertIn("HYPOTHESIS", output)
        self.assertIn("not collected yet", self.run_cli(competitors_cli, "list", *args)[1])
        self.assertEqual(self.run_cli(competitors_cli, "confirm", *args, "--name", "Nobody")[0], 2)


if __name__ == "__main__":
    unittest.main()
