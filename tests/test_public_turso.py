"""Turso snapshots and public mode. No network: Turso is a fake in memory."""

import base64
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bizlens import db, turso
from bizlens.web import public as public_module
from bizlens.web.app import JOBS_KEY, PERSIST_KEY
from bizlens.web.public import OWNER_COOKIE, PublicConfig, RateLimiter, client_ip
from bizlens.web.security import CSRF_KEY
from tests.test_analysis import database
from tests.test_dashboard import WebCase

HOST = "bizlens-demo.onrender.com"
CODE = "correct horse battery staple 42"
TOKEN = "secret-token-value"


class FakeReply:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = str(body)

    def json(self):
        return self._body


class FakeTurso:
    """Answers the /v2/pipeline protocol from a real in-memory SQLite database."""

    def __init__(self):
        self.database = sqlite3.connect(":memory:", check_same_thread=False)
        self.trust_env = True
        self.blocked = False
        self.calls = 0
        self.urls = set()

    @staticmethod
    def _decode(arg):
        kind = arg["type"]
        if kind == "null":
            return None
        if kind == "integer":
            return int(arg["value"])
        if kind == "blob":
            return base64.b64decode(arg["base64"])
        return arg["value"]

    @staticmethod
    def _encode(value):
        if value is None:
            return {"type": "null"}
        if isinstance(value, bytes):
            return {"type": "blob", "base64": base64.b64encode(value).decode()}
        if isinstance(value, int):
            return {"type": "integer", "value": str(value)}
        return {"type": "text", "value": str(value)}

    def post(self, url, json, timeout, headers):
        self.calls += 1
        self.urls.add(url)
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return FakeReply(401, {"error": "unauthorized"})
        results = []
        for item in json["requests"]:
            if item["type"] == "close":
                results.append({"type": "ok", "response": {"type": "close"}})
                continue
            if self.blocked and not item["stmt"]["sql"].startswith(("SELECT", "CREATE")):
                results.append({"type": "error", "error": {
                    "message": "Operation was blocked", "code": "BLOCKED"}})
                continue
            stmt = item["stmt"]
            cursor = self.database.execute(stmt["sql"], [self._decode(a) for a in stmt["args"]])
            rows = [[self._encode(v) for v in row] for row in cursor.fetchall()]
            self.database.commit()
            results.append({"type": "ok", "response": {"type": "execute", "result": {
                "cols": [], "rows": rows, "affected_row_count": cursor.rowcount}}})
        return FakeReply(200, {"baton": None, "results": results})


def make_store(fake, keep=0):
    settings = turso.TursoSettings("libsql://bizlens-me.turso.io", TOKEN, True, keep)
    return turso.SnapshotStore(turso.TursoClient(settings, session=fake))


def counts(path):
    connection = db.connect(path)
    try:
        return db.row_counts(connection)
    finally:
        connection.close()


class TestTursoSettings(unittest.TestCase):

    def test_token_only_goes_to_turso_over_https(self):
        self.assertEqual(turso.http_url("libsql://bizlens-me.turso.io"),
                         "https://bizlens-me.turso.io/v2/pipeline")
        for bad in ("https://evil.example", "http://bizlens-me.turso.io",
                    "https://bizlens-me.turso.io.evil.example", "https://a:b@x.turso.io",
                    "https://x.turso.io:8443"):
            with self.subTest(url=bad), self.assertRaises(turso.TursoError):
                turso.http_url(bad)

    def test_not_configured_and_misconfigured(self):
        self.assertIsNone(turso.store_from_environment({}))
        with self.assertRaisesRegex(turso.TursoError, "FREE_PLAN"):
            turso.store_from_environment({"TURSO_DATABASE_URL": "libsql://a-b.turso.io",
                                          "TURSO_AUTH_TOKEN": "x"})
        with self.assertRaisesRegex(turso.TursoError, "AUTH_TOKEN"):
            turso.store_from_environment({"TURSO_DATABASE_URL": "libsql://a-b.turso.io",
                                          "TURSO_FREE_PLAN_CONFIRMED": "yes"})

    def test_errors_never_contain_the_token(self):
        settings = turso.TursoSettings("libsql://bizlens-me.turso.io", "wrong", True)
        store = turso.SnapshotStore(turso.TursoClient(settings, session=FakeTurso()))
        with self.assertRaises(turso.TursoError) as caught:
            store.latest()
        self.assertNotIn("wrong", str(caught.exception))
        self.assertIn("token", str(caught.exception))


class TestSnapshots(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.local = self.folder / "local.db"
        connection, _ = database(str(self.local))
        connection.close()
        self.fake = FakeTurso()

    def upload_local(self):
        store = make_store(self.fake)
        self.assertIn("Saved snapshot", store.save(self.local, force_new_base=True))
        return store

    def test_round_trip_after_a_restart_with_an_empty_disk(self):
        self.upload_local()
        restored = self.folder / "render" / "bizlens.db"
        store = make_store(self.fake)                 # a new process
        self.assertIn("Restored snapshot", store.restore(restored))
        self.assertEqual(counts(restored), counts(self.local))
        self.assertFalse(self.fake.trust_env)

    def test_restore_never_overwrites_and_then_refuses_to_save(self):
        self.upload_local()
        existing = self.folder / "existing.db"
        existing.write_bytes(b"keep me")
        store = make_store(self.fake)
        self.assertIn("already existed", store.restore(existing))
        self.assertEqual(existing.read_bytes(), b"keep me")
        with self.assertRaises(turso.TursoError):
            store.save(self.local)

    def test_empty_turso_starts_empty_and_saves_later(self):
        store = make_store(self.fake)
        target = self.folder / "new.db"
        self.assertIn("no snapshot", store.restore(target))
        self.assertFalse(target.exists())
        connection = db.connect(target)
        connection.close()
        self.assertIn("Saved snapshot", store.save(target))
        self.assertEqual(store.save(target), "No change since the last snapshot.")

    def test_no_save_without_a_completed_restore(self):
        with self.assertRaisesRegex(turso.TursoError, "no restore"):
            make_store(self.fake).save(self.local)

    def test_a_newer_snapshot_elsewhere_stops_saving(self):
        self.upload_local()
        first, second = make_store(self.fake), make_store(self.fake)
        first.restore(self.folder / "a.db")
        second.restore(self.folder / "b.db")
        for path in (self.folder / "a.db", self.folder / "b.db"):
            connection = db.connect(path)
            connection.execute("UPDATE companies SET name = ?", (path.name,))
            connection.commit()
            connection.close()
        first.save(self.folder / "a.db")
        with self.assertRaisesRegex(turso.TursoError, "newer snapshot"):
            second.save(self.folder / "b.db")

    def test_damaged_snapshot_is_refused(self):
        self.upload_local()
        self.fake.database.execute("UPDATE bizlens_chunks SET data = ?", (b"garbage",))
        target = self.folder / "damaged.db"
        with self.assertRaises(turso.TursoError):
            make_store(self.fake).restore(target)
        self.assertFalse(target.exists())

    def test_blocked_quota_stops_without_charging(self):
        store = self.upload_local()
        connection = db.connect(self.local)
        connection.execute("UPDATE companies SET name = 'changed'")
        connection.commit()
        connection.close()
        self.fake.blocked = True
        with self.assertRaisesRegex(turso.TursoLimit, "Nothing was charged"):
            store.save(self.local)

    def test_own_budget_stops_before_the_free_limits(self):
        with mock.patch.object(turso, "MONTHLY_WRITE_BUDGET", 3):
            with self.assertRaisesRegex(turso.TursoLimit, "budget"):
                make_store(self.fake).save(self.local, force_new_base=True)
        self.assertEqual(self.fake.database.execute(
            "SELECT count(*) FROM bizlens_snapshots").fetchone()[0], 0)

    def test_snapshots_are_kept_unless_the_owner_sets_a_limit(self):
        for keep, expected in ((0, 3), (2, 2)):
            with self.subTest(keep=keep):
                fake = FakeTurso()
                store = make_store(fake, keep)
                store.save(self.local, force_new_base=True)
                for name in ("one", "two"):
                    connection = db.connect(self.local)
                    connection.execute("UPDATE companies SET name = ?", (name + str(keep),))
                    connection.commit()
                    connection.close()
                    store.save(self.local)
                self.assertEqual(fake.database.execute(
                    "SELECT count(*) FROM bizlens_snapshots").fetchone()[0], expected)


class TestPublicHelpers(unittest.TestCase):

    def test_config_needs_host_and_long_code(self):
        self.assertIsNone(PublicConfig.from_environment({}))
        with self.assertRaises(ValueError):
            PublicConfig.from_environment({"BIZLENS_PUBLIC_HOST": HOST,
                                           "BIZLENS_OWNER_CODE": "short"})
        with self.assertRaises(ValueError):
            PublicConfig.from_environment({"BIZLENS_PUBLIC_HOST": "http://x/",
                                           "BIZLENS_OWNER_CODE": CODE})
        config = PublicConfig.from_environment({
            "BIZLENS_PUBLIC_HOST": HOST, "BIZLENS_OWNER_CODE": CODE,
            "BIZLENS_PUBLIC_MAX_PAGES": "500", "BIZLENS_GEMINI_DAILY_LIMIT": "x"})
        self.assertEqual((config.max_pages, config.gemini_per_day), (20, 5))

    def test_owner_session_is_signed_and_expires(self):
        config = PublicConfig(HOST, CODE)
        value = config.session_value()
        self.assertTrue(config.session_valid(value))
        self.assertFalse(config.session_valid(value[:-1] + "0"))
        self.assertFalse(config.session_valid(value, now=time.time() + 13 * 3600))
        self.assertFalse(PublicConfig(HOST, CODE).session_valid(value))  # other server
        self.assertFalse(config.session_valid("9999999999.x"))

    def test_rate_limiter(self):
        limiter = RateLimiter()
        self.assertEqual([limiter.allow("a", 2, 60, now=t) for t in (0, 1, 2, 61, 62)],
                         [True, True, False, True, True])

    def test_gemini_count_skips_offline_rechecks(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE analyses (engine TEXT, created_at TEXT)")
        now = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        connection.executemany("INSERT INTO analyses VALUES (?, ?)", [
            ("gemini:m", now), ("python-recheck", now), ("gemini:m", "2020-01-01T00:00:00")])
        self.assertEqual(public_module.gemini_requests_last_day(connection), 1)


class PublicCase(WebCase):

    async def asyncSetUp(self):
        self.fake = FakeTurso()
        self.store = make_store(self.fake)
        self.store.base_id = 0                 # as after restoring an empty Turso
        await super().asyncSetUp()

    async def start(self, **options):
        options.setdefault("public", PublicConfig(HOST, CODE))
        options.setdefault("snapshots", self.store)
        await super().start(**options)
        self.app[PERSIST_KEY].delay = 0
        self.started = []

        def fake_collect(url, max_pages, extras):
            self.started.append((url, max_pages, extras))
            job = type("Job", (), {"id": len(self.started)})()
            return job
        self.app[JOBS_KEY].collect = fake_collect

    async def get(self, path, status=200, **headers):
        response = await self.client.get(path, headers={"Host": HOST, **headers},
                                         allow_redirects=False)
        self.assertEqual(response.status, status, path)
        return await response.text()

    async def post(self, path, data, **options):
        headers = {"Host": HOST, **options.pop("headers", {})}
        return await super().post(path, data, headers=headers, **options)

    async def sign_in(self):
        response = await self.post("/owner", {"code": CODE})
        self.assertEqual(response.status, 303)
        self.assertIn(OWNER_COOKIE, response.cookies)
        cookie = response.cookies[OWNER_COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.client.session.cookie_jar.update_cookies({OWNER_COOKIE: cookie.value})


class TestPublicMode(PublicCase):

    async def test_only_the_public_host_is_answered(self):
        await self.get("/research")
        response = await self.client.get("/research")          # 127.0.0.1
        self.assertEqual(response.status, 403)
        response = await self.client.get("/healthz", headers={"Host": "10.0.0.5:10000"})
        self.assertEqual(response.status, 200)

    async def test_visitors_see_the_demo_banner_but_no_owner_controls(self):
        html = await self.get(f"/c/acme.test/overview?run={self.run_id}")
        self.assertIn("Public demo", html)
        self.assertNotIn("Run analysis", html)
        self.assertNotIn('href="/settings"', html)
        self.analyze()
        html = await self.get(f"/c/acme.test/evidence?run={self.run_id}")
        self.assertNotIn('action="/review"', html)
        await self.get("/settings", 403)

    async def test_visitors_cannot_send_to_gemini_or_record_decisions(self):
        self.analyze()
        claim_id = self.db().execute("SELECT id FROM claims LIMIT 1").fetchone()[0]
        for path, data in (
                ("/review", {"claim": claim_id, "decision": "approve", "back": "/evidence"}),
                ("/c/acme.test/analyze", {"step": "profile", "consent": "send-one-request"}),
                ("/c/acme.test/competitors", {"name": "Rival"}),
                ("/c/acme.test/competitors/status", {"name": "Rival", "action": "confirm"})):
            with self.subTest(path=path):
                response = await self.post(path, data)
                self.assertEqual(response.status, 403)
        self.assertEqual(self.built, 0)
        self.assertEqual(self.db().execute("SELECT count(*) FROM review_events").fetchone()[0], 0)

    async def test_owner_sign_in(self):
        response = await self.post("/owner", {"code": "wrong code"})
        self.assertEqual(response.status, 403)
        await self.sign_in()
        html = await self.get("/settings")
        self.assertIn("Turso snapshots on", html)
        self.assertNotIn(CODE, html)
        html = await self.get(f"/c/acme.test/overview?run={self.run_id}")
        self.assertIn("Run analysis", html)

    async def test_sign_in_attempts_are_limited(self):
        statuses = [(await self.post("/owner", {"code": "nope"})).status for _ in range(6)]
        self.assertEqual(statuses, [403] * 5 + [429])
        self.assertEqual((await self.post("/owner", {"code": CODE})).status, 429)

    async def test_visitor_collections_are_capped(self):
        statuses = []
        for _ in range(4):
            response = await self.post("/collect", {
                "url": "https://example.com", "max_pages": "50",
                "extra": "https://example.com/a\nhttps://example.com/b"})
            statuses.append(response.status)
        self.assertEqual(statuses, [303, 303, 303, 429])
        self.assertEqual(self.started[0][1], 10)
        response = await self.post("/collect", {
            "url": "https://example.org", "extra": "\n".join(
                f"https://example.org/{n}" for n in range(3))})
        self.assertEqual(response.status, 400)

    async def test_owner_collections_keep_the_normal_limits(self):
        await self.sign_in()
        await self.post("/collect", {"url": "https://example.com", "max_pages": "50"})
        self.assertEqual(self.started[0][1], 50)

    async def test_daily_gemini_cap_counts_saved_requests(self):
        await self.start(public=PublicConfig(HOST, CODE, gemini_per_day=1))
        await self.sign_in()
        self.analyze()                               # one request in the last day
        html = await self.get(f"/c/acme.test/analyze?run={self.run_id}")
        form = {name: value for name, value in __import__("re").findall(
            r'name="(payload|nonce|run|step)" value="([^"]*)"', html)}
        response = await self.post("/c/acme.test/analyze",
                                   {**form, "consent": "send-one-request"})
        self.assertEqual(response.status, 429, await response.text())
        self.assertEqual(self.built, 0)

    async def test_changes_are_copied_to_turso_and_refused_when_paused(self):
        await self.post("/collect", {"url": "https://example.com"})
        await self.app[PERSIST_KEY].flush()
        self.assertEqual(self.fake.database.execute(
            "SELECT count(*) FROM bizlens_snapshots WHERE complete = 1").fetchone()[0], 1)
        self.store.paused = "A plan limit was reached."
        html = await self.get("/research")
        self.assertIn("Saving is paused", html)
        response = await self.post("/collect", {"url": "https://example.com"})
        self.assertEqual(response.status, 503)

    async def test_forwarded_address_uses_the_proxy_entry(self):
        request = type("R", (), {"headers": {"X-Forwarded-For": "1.1.1.1, 203.0.113.9"},
                                 "remote": "10.0.0.1"})()
        self.assertEqual(client_ip(request), "203.0.113.9")


class TestRestartPersistence(unittest.IsolatedAsyncioTestCase):
    """Saves through the web app, 'restarts' with an empty disk, reads it back."""

    async def test_research_survives_a_restart(self):
        fake = FakeTurso()
        with tempfile.TemporaryDirectory() as first_disk, \
                tempfile.TemporaryDirectory() as second_disk:
            first = Path(first_disk) / "bizlens.db"
            store = make_store(fake)
            store.restore(first)                     # empty Turso
            connection, _ = database(str(first))
            connection.close()
            store.save(first)
            second = Path(second_disk) / "bizlens.db"
            make_store(fake).restore(second)
            self.assertEqual(counts(second), counts(first))
            self.assertGreater(counts(second)["pages"], 0)


if __name__ == "__main__":
    unittest.main()
