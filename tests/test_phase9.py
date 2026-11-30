"""Phase 9: database safety, security limits and reliability."""

import asyncio
import contextlib
import gzip
import io
import logging
import re
import sqlite3
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from aiohttp import web

from bizlens import db, dbtool
from bizlens.analysis import service
from bizlens.analysis.provider import ProviderConfigError
from bizlens.analyze import make_provider
from bizlens.config import Settings
from bizlens.web import app as web_app
from bizlens.web import jobs
from tests.test_analysis import GOOD_ANSWER, FakeProvider, database
from tests.test_collector import CollectorTestCase, html
from tests.test_dashboard import ANSWER, TestCollectionFromTheWeb, WebCase

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"


def version_4(path: Path):
    old = sqlite3.connect(path)
    old.executescript((FIXTURES / "schema_v4.sql").read_text())
    old.executescript("""
      INSERT INTO companies VALUES (1,'acme.test','Acme','u','t');
      INSERT INTO crawl_runs VALUES (1,1,'u','u','completed','t','t','[]');
      INSERT INTO sources VALUES (1,1,'https://acme.test/','Home','company_website','t');
      INSERT INTO analyses (id,crawl_run_id,kind,engine,created_at,status,prompt_version)
        VALUES (1,1,'profile','x','t','saved','phase4-profile-1');
      INSERT INTO claims (id,crawl_run_id,analysis_id,section,statement,label,human_review)
        VALUES (1,1,1,'overview:industry','a','interpretation','approved');
      INSERT INTO claim_evidence VALUES (1,1,1,'a quote');
    """)
    old.commit()
    old.close()


def rows(path: Path, table: str):
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return connection.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        connection.close()


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class TestMigrationFromVersion4(TempCase):

    def test_upgrade_keeps_rows_and_makes_a_verified_backup(self):
        path = self.folder / "four.db"
        version_4(path)
        before = {t: rows(path, t) for t in ("claims", "claim_evidence", "analyses", "sources")}
        connection = db.connect(path)
        self.addCleanup(connection.close)
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 5)
        self.assertEqual(db.check(connection), [])
        for table, expected in before.items():
            self.assertEqual(rows(path, table), expected, table)
        (copy,) = (self.folder / "backups").glob("four-v4-*.db")
        self.assertEqual(dbtool.verify(copy)[0], 4)

    def test_interrupted_upgrade_changes_nothing(self):
        path = self.folder / "four.db"
        version_4(path)
        real = db._statements

        def fail_part_way(script):
            return [*real(script)[:-3], "THIS IS NOT SQL;"]
        with mock.patch.object(db, "_statements", fail_part_way), \
                self.assertRaises(sqlite3.OperationalError):
            db.connect(path)
        check = sqlite3.connect(path)
        self.addCleanup(check.close)
        self.assertEqual(check.execute("PRAGMA user_version").fetchone()[0], 4)
        self.assertIsNone(check.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'review_events'").fetchone())

    def test_duplicate_evidence_stops_the_upgrade_without_deleting(self):
        path = self.folder / "four.db"
        version_4(path)
        old = sqlite3.connect(path)
        old.execute("INSERT INTO claim_evidence VALUES (2,1,1,'a quote')")
        old.commit()
        old.close()
        with self.assertRaisesRegex(db.DatabaseError, "duplicate evidence"):
            db.connect(path)
        self.assertEqual(len(rows(path, "claim_evidence")), 2)

    def test_a_bad_backup_stops_the_upgrade(self):
        path = self.folder / "four.db"
        version_4(path)
        counts = iter([{"claims": 0}, {"claims": 1}])
        with mock.patch.object(db, "row_counts", lambda c: next(counts)), \
                self.assertRaisesRegex(db.DatabaseError, "backup did not verify"):
            db.connect(path)
        self.assertEqual(rows(path, "claims").__len__(), 1)

    def test_newer_database_is_refused(self):
        path = self.folder / "new.db"
        newer = sqlite3.connect(path)
        newer.execute("PRAGMA user_version = 99")
        newer.close()
        with self.assertRaisesRegex(db.DatabaseError, "newer version"):
            db.connect(path)

    def test_reading_a_current_database_does_not_write(self):
        path = self.folder / "now.db"
        db.connect(path).close()
        before = path.read_bytes()
        connection = db.connect(path)
        connection.execute("SELECT * FROM companies").fetchall()
        connection.close()
        self.assertEqual(path.read_bytes(), before)


class TestBackupAndRestore(TempCase):

    def setUp(self):
        super().setUp()
        self.path = self.folder / "live.db"
        connection, run_id = database(self.path)
        service.analyze_run(connection, run_id, FakeProvider(GOOD_ANSWER))
        connection.close()

    def run_tool(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = dbtool.main([*args])
        return code, output.getvalue()

    def test_backup_then_restore_to_a_new_file(self):
        code, output = self.run_tool("backup", "--db", str(self.path))
        self.assertEqual(code, 0, output)
        (copy,) = (self.folder / "backups").glob("live-manual-*.db")
        connection = sqlite3.connect(self.path)
        connection.execute("DELETE FROM claims")      # damage the live copy
        connection.commit()
        connection.close()
        damaged, original = self.path.read_bytes(), copy.read_bytes()
        target = self.folder / "restored.db"
        code, output = self.run_tool("restore", str(copy), "--to", str(target))
        self.assertEqual(code, 0, output)
        self.assertEqual(rows(target, "claims"), rows(copy, "claims"))
        self.assertTrue(rows(target, "claims"))
        self.assertEqual(self.path.read_bytes(), damaged, "live file must not change")
        self.assertEqual(copy.read_bytes(), original, "backup must not change")

    def test_restore_never_overwrites(self):
        before = self.path.read_bytes()
        copy = self.folder / "copy.db"
        copy.write_bytes(before)
        code, output = self.run_tool("restore", str(copy), "--to", str(self.path))
        self.assertEqual(code, 1)
        self.assertIn("never overwrites", output)
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_or_missing_backup_is_rejected(self):
        bad = self.folder / "bad.db"
        bad.write_bytes(b"not a database" * 100)
        for source in (bad, self.folder / "missing.db"):
            target = self.folder / f"out-{source.stem}.db"
            code, _ = self.run_tool("restore", str(source), "--to", str(target))
            self.assertEqual(code, 1)
            self.assertFalse(target.exists())

    def test_check_reports_cross_company_links(self):
        self.assertEqual(self.run_tool("check", "--db", str(self.path))[0], 0)
        connection = sqlite3.connect(self.path)
        connection.executescript(
            "INSERT INTO companies VALUES (9,'other.test',NULL,'u','t');"
            "UPDATE sources SET company_id = 9 WHERE id = 1;")
        connection.close()
        code, output = self.run_tool("check", "--db", str(self.path))
        self.assertEqual(code, 1)
        self.assertIn("cross companies", output)


class TestCompressedResponses(CollectorTestCase):

    def compressed(self, payload: bytes, encoding: str):
        async def handler(request):
            return web.Response(body=payload, headers={
                "Content-Encoding": encoding, "Content-Type": "text/html"})
        return handler

    async def test_gzip_and_deflate_pages_are_read(self):
        page = html("Home").encode()
        for encoding, payload in (("gzip", gzip.compress(page)),
                                  ("deflate", zlib.compress(page))):
            with self.subTest(encoding=encoding):
                self.site.routes["/"] = self.compressed(payload, encoding)
                result = await self.run_collect()
                self.assertEqual([p.title for p in result.pages], ["Home"])

    async def test_decompression_bomb_is_stopped_at_the_limit(self):
        bomb = gzip.compress(b"<html>" + b"a" * 20_000_000)
        self.assertLess(len(bomb), 50_000)
        self.site.routes["/"] = self.compressed(bomb, "gzip")
        result = await self.run_collect(max_bytes=100_000)
        self.assertEqual(self.reasons(result), {"too_large"})

    async def test_unknown_or_damaged_encoding_is_refused(self):
        for encoding, payload, reason in (("br", b"x", "unsupported_encoding"),
                                          ("gzip", b"not gzip", "bad_encoding")):
            with self.subTest(encoding=encoding):
                self.site.routes["/"] = self.compressed(payload, encoding)
                self.assertIn(reason, self.reasons(await self.run_collect()))


class TestInterruptedCollections(TestCollectionFromTheWeb):

    def attempts(self):
        return [tuple(r) for r in self.db().execute(
            "SELECT status, domain FROM collection_attempts ORDER BY id")]

    async def hang(self):
        async def slow(request):
            await asyncio.sleep(20)
        self.site.routes["/"] = slow
        response = await self.post("/collect", {"url": self.url})
        await asyncio.sleep(0.2)
        return response.headers["Location"]

    async def test_cancel_saves_nothing_and_is_recorded(self):
        job = await self.hang()
        response = await self.post(f"{job}/cancel", {})
        self.assertEqual(response.status, 303)
        await asyncio.sleep(0.2)
        state = await (await self.client.get(f"{job}/status")).json()
        self.assertEqual(state["status"], "failed")
        self.assertIn("Cancelled", state["message"])
        self.assertEqual(self.attempts(), [("cancelled", "shop.test")])
        self.assertIsNone(self.db().execute(
            "SELECT 1 FROM companies WHERE domain = 'shop.test'").fetchone())
        self.assertEqual((await self.post(f"{job}/cancel", {})).status, 400)
        self.assertIn("cancelled", await self.page("/research"))

    async def test_cancel_needs_the_token(self):
        job = await self.hang()
        response = await self.client.post(f"{job}/cancel", data={})
        self.assertEqual(response.status, 403)

    async def test_shutdown_marks_interrupted(self):
        await self.hang()
        await self.client.close()
        self.client = None
        self.assertEqual(self.attempts(), [("interrupted", "shop.test")])
        await self.start()

    async def test_leftover_running_records_are_marked_at_startup(self):
        jobs.record_start(self.path, "https://old.test")
        self.assertEqual(jobs.mark_interrupted(self.path), 1)
        self.assertEqual(self.attempts(), [("interrupted", "old.test")])

    async def test_hourly_limit(self):
        self.site.routes["/"] = html("Home")
        with mock.patch.dict(jobs.LIMITS, {"collect": 2}):
            for _ in range(2):
                await self.finish_job(await self.post("/collect", {"url": self.url}))
            response = await self.post("/collect", {"url": self.url})
        self.assertEqual(response.status, 409)
        self.assertIn("Hourly limit", await response.text())


# The imported base class's own tests already run in test_dashboard.
for name in ("test_collection_saves_a_report_without_using_ai", "test_refusal_is_explained",
             "test_only_one_job_at_a_time"):
    setattr(TestInterruptedCollections, name, None)
del TestCollectionFromTheWeb


class TestDuplicateSends(WebCase):

    async def test_one_confirmation_sends_only_once(self):
        text = await self.page("/c/acme.test/analyze")
        form = {"run": str(self.run_id), "step": "profile", "consent": "send-one-request",
                "payload": re.search(r'name="payload" value="(\w+)"', text).group(1),
                "nonce": re.search(r'name="nonce" value="([\w-]+)"', text).group(1)}
        self.provider = FakeProvider(ANSWER)
        await self.finish_job(await self.post("/c/acme.test/analyze", form))
        again = await self.post("/c/acme.test/analyze", form)
        self.assertEqual(again.status, 409)
        self.assertIn("already used", await again.text())
        self.assertEqual(len(self.provider.calls), 1)
        missing = await self.post("/c/acme.test/analyze", {**form, "nonce": "made-up"})
        self.assertEqual((missing.status, len(self.provider.calls)), (409, 1))


class TestHardening(WebCase):

    async def test_headers(self):
        headers = (await self.client.get("/research")).headers
        for name, value in (("X-Frame-Options", "SAMEORIGIN"),
                            ("X-Content-Type-Options", "nosniff"),
                            ("Cross-Origin-Opener-Policy", "same-origin"),
                            ("Cross-Origin-Resource-Policy", "same-origin")):
            self.assertEqual(headers[name], value)
        self.assertIn("frame-ancestors 'self'", headers["Content-Security-Policy"])
        self.assertNotIn("Set-Cookie", headers)

    async def test_internal_errors_reveal_nothing(self):
        with mock.patch.object(web_app.research, "companies",
                               side_effect=RuntimeError("secret /home/path detail")), \
                self.assertLogs("bizlens.web", "ERROR") as logs:
            response = await self.client.get("/research")
        body = await response.text()
        self.assertEqual(response.status, 500)
        for leak in ("secret", "Traceback", "/home/"):
            self.assertNotIn(leak, body)
            self.assertNotIn(leak, "\n".join(logs.output))

    async def test_health(self):
        self.assertEqual(await (await self.client.get("/healthz")).json(), {"status": "ok"})
        with mock.patch.object(web_app, "connect", side_effect=OSError("disk /secret")), \
                self.assertLogs("bizlens.web", "ERROR"):
            response = await self.client.get("/healthz")
        self.assertEqual((response.status, await response.json()),
                         (503, {"status": "unavailable"}))

    async def test_malformed_collection_input(self):
        for url in ("", "   ", "http://", "https://exa mple.com", "https://a.com:99999",
                    "https://user:pw@example.com", "gopher://example.com",
                    "https://[::1", "http://example.com\\@127.0.0.1", "x" * 5000):
            with self.subTest(url=url[:40]):
                self.assertEqual((await self.post("/collect", {"url": url})).status, 400)

    async def test_oversized_body_is_refused(self):
        response = await self.post("/collect", {"url": "a" * 100_000})
        self.assertEqual(response.status, 413)

    async def test_injection_text_is_only_ever_data(self):
        payload = "' OR 1=1; DROP TABLE claims; --"
        service.analyze_run(self.db(), self.run_id, FakeProvider(ANSWER))
        count = lambda: tuple(self.db().execute("SELECT COUNT(*) FROM claims").fetchone())
        before = count()
        self.assertGreater(before[0], 0)
        for path in (f"/research?q={payload}&industry={payload}&since={payload}",
                     f"/evidence?q={payload}&company={payload}&status={payload}",
                     f"/compare?a={payload}&b=acme.test"):
            await self.page(path)
        await self.page(f"/c/{payload}/overview", 404)
        self.assertEqual(count(), before)

    async def test_review_cannot_inject_headers(self):
        response = await self.post("/review", {"claim": "1", "decision": "approve",
                                               "back": "/c/x\r\nSet-Cookie: a=1"})
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertLess(response.status, 500)


class TestSecretsAndPolicy(unittest.TestCase):

    def test_missing_key_or_confirmation_builds_nothing(self):
        for settings in (Settings(), Settings(gemini_api_key="k")):
            with self.assertRaises(ProviderConfigError):
                make_provider(settings, "gemini-3.5-flash-lite")

    def test_only_google_is_used_for_ai(self):
        source = "\n".join(p.read_text() for p in (ROOT / "bizlens").rglob("*.py"))
        self.assertNotRegex(source, r"(?m)^\s*(from|import) (anthropic|openai)\b")
        self.assertEqual(source.count("genai.Client("), 1)

    def test_browser_files_never_reference_the_key(self):
        for pattern in ("static/js/*.js", "static/*.html", "templates/*.html"):
            for path in (ROOT / "bizlens" / "web").glob(pattern):
                with self.subTest(path=path.name):
                    self.assertNotRegex(path.read_text(), r"gemini_api_key|AIza[0-9A-Za-z_-]{10}")

    def test_env_files_are_ignored_and_example_is_empty(self):
        ignore = (ROOT / ".gitignore").read_text().split()
        for entry in (".env", ".env.*", "data/"):
            self.assertIn(entry, ignore)
        self.assertRegex((ROOT / ".env.example").read_text(), r"(?m)^GEMINI_API_KEY=$")

    def test_sql_uses_placeholders(self):
        """Only constant table or column names may be formatted into SQL."""
        allowed = {"table", "name", "marks", "names", "column", "statement", "path.stem"}
        for path in (ROOT / "bizlens").rglob("*.py"):
            for match in re.finditer(
                    r'f"[^"\n]*\b(?:SELECT|INSERT INTO|UPDATE|DELETE FROM|PRAGMA|ALTER TABLE)\b'
                    r'[^"\n]*"', path.read_text()):
                used = set(re.findall(r"\{([\w.]+)", match.group(0)))
                with self.subTest(file=path.name, sql=match.group(0)[:60]):
                    self.assertLessEqual(used, allowed | {"SCHEMA_VERSION"})


if __name__ == "__main__":
    unittest.main()
