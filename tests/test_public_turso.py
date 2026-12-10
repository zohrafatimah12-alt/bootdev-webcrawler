"""Turso snapshots and public mode. No network: Turso is a fake in memory."""

import base64
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bizlens import db, turso
import asyncio
import re
import shutil
from datetime import datetime, timedelta, timezone

from bizlens.analysis.provider import QuotaExceededError
from bizlens.safety import SafetyPolicy
from bizlens.web.app import PERSIST_KEY
from bizlens.web.public import OWNER_COOKIE, PublicConfig, RateLimiter
from bizlens.web.quota import Limits, Quota
from bizlens.web.workspaces import Workspaces
from tests.test_analysis import HOME, FakeProvider, database
from tests.test_collector import LocalResolver, Site, html
from tests.test_dashboard import SECRET as GEMINI_KEY, WebCase

HOST = "bizlens-demo.onrender.com"
CODE = "correct horse battery staple 42"
TOKEN = "secret-token-value"
SECRET = "server-secret-for-tests-0123456789-abcdef"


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
        self.fake.database.execute("UPDATE bizlens_file_chunks SET data = ?", (b"garbage",))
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
            "SELECT count(*) FROM bizlens_files").fetchone()[0], 0)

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
                    "SELECT count(*) FROM bizlens_files").fetchone()[0], expected)


def public_config(**limits):
    return PublicConfig(HOST, CODE, SECRET.encode(), Limits(**limits))


class TestPublicHelpers(unittest.TestCase):

    def test_config_needs_host_code_and_secret(self):
        base = {"BIZLENS_PUBLIC_HOST": HOST, "BIZLENS_OWNER_CODE": CODE,
                "BIZLENS_SECRET_KEY": SECRET}
        self.assertIsNone(PublicConfig.from_environment({}))
        for change in ({"BIZLENS_OWNER_CODE": "short"}, {"BIZLENS_PUBLIC_HOST": "http://x/"},
                       {"BIZLENS_SECRET_KEY": "short"}, {"BIZLENS_SECRET_KEY": CODE + "x" * 9,
                                                          "BIZLENS_OWNER_CODE": CODE + "x" * 9}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                PublicConfig.from_environment({**base, **change})
        config = PublicConfig.from_environment({
            **base, "BIZLENS_LIMIT_MAX_PAGES": "500", "BIZLENS_LIMIT_GEMINI_PER_DAY": "x"})
        self.assertEqual((config.limits.max_pages, config.limits.gemini_per_day), (100, 20))

    def test_owner_session_is_signed_expires_and_survives_restarts(self):
        config = public_config()
        value = config.session_value()
        self.assertTrue(config.session_valid(value))
        self.assertTrue(public_config().session_valid(value))          # same secret
        self.assertFalse(config.session_valid(value[:-1] + "0"))
        self.assertFalse(config.session_valid(value, now=time.time() + 13 * 3600))
        other = PublicConfig(HOST, CODE + "!", SECRET.encode(), Limits())
        self.assertFalse(other.session_valid(value))                   # code changed

    def test_workspace_cookies_cannot_be_forged(self):
        with tempfile.TemporaryDirectory() as folder:
            spaces = Workspaces(folder, SECRET.encode())
            workspace = spaces.new_id()
            signed = spaces.sign(workspace)
            self.assertEqual(spaces.verify(signed), workspace)
            for bad in (None, "", workspace, f"{workspace}.00", "../x.y",
                        Workspaces(folder, b"other" * 8).sign(workspace)):
                self.assertIsNone(spaces.verify(bad))
            with self.assertRaises(ValueError):
                spaces.path("../../etc/passwd")
            self.assertNotEqual(spaces.visitor_hash("1.2.3.4"), "1.2.3.4")

    def test_rate_limiter(self):
        limiter = RateLimiter()
        self.assertEqual([limiter.allow("a", 2, 60, now=t) for t in (0, 1, 2, 61, 62)],
                         [True, True, False, True, True])


class TestQuota(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "control.db"
        self.now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)

    def quota(self, **limits):
        return Quota(self.path, Limits(**limits))

    def test_visitor_and_site_ai_limits(self):
        quota = self.quota(gemini_per_visitor_day=2, gemini_per_day=3, gemini_per_month=4)
        for _ in range(2):
            self.assertEqual(quota.ai_refusal("w1", "v1", now=self.now), "")
            quota.record("gemini", "w1", "v1", now=self.now)
        self.assertIn("2 AI requests a day", quota.ai_refusal("w1", "v1", now=self.now))
        self.assertIn("2 AI requests a day", quota.ai_refusal("w1", "v9", now=self.now))
        self.assertEqual(quota.ai_refusal("w2", "v2", now=self.now), "")
        quota.record("gemini", "w2", "v2", now=self.now)
        self.assertIn("Today's shared", quota.ai_refusal("w3", "v3", now=self.now))
        self.assertIn("Today's shared", quota.ai_refusal("w3", "v3", owner=True, now=self.now))
        later = self.now + timedelta(days=2)
        quota.record("gemini", "w4", "v4", now=later)
        self.assertIn("month", quota.ai_refusal("w5", "v5", now=later))
        self.assertEqual(quota.ai_refusal("w5", "v5", now=datetime(2027, 1, 2, tzinfo=timezone.utc)), "")

    def test_google_quota_error_pauses_everyone(self):
        quota = self.quota(ai_pause_minutes=60)
        quota.pause_ai("Google said so.", now=self.now)
        self.assertIn("paused", quota.ai_refusal("w", "v", owner=True, now=self.now))
        self.assertEqual(quota.ai_refusal("w", "v", now=self.now + timedelta(minutes=61)), "")

    def test_collection_limits_protect_sites_and_the_server(self):
        quota = self.quota(collect_per_visitor_hour=2, collect_per_domain_day=3,
                           collect_per_hour=5)
        for n in range(2):
            quota.record("collect", "w1", "v1", "a.test", now=self.now)
        self.assertIn("an hour", quota.collect_refusal("w1", "v1", "b.test", now=self.now))
        self.assertEqual(quota.collect_refusal("w1", "v1", "b.test", owner=True, now=self.now), "")
        quota.record("collect", "w2", "v2", "a.test", now=self.now)
        self.assertIn("a.test has been collected", quota.collect_refusal("w3", "v3", "a.test",
                                                                         now=self.now))
        self.assertEqual(quota.collect_refusal("w3", "v3", "c.test", now=self.now), "")

    def test_counts_survive_a_new_process(self):
        self.quota().record("gemini", "w", "v", now=self.now)
        self.assertEqual(self.quota().usage(now=self.now)["gemini_day"], 1)


class PublicCase(WebCase):
    """A public site with a fake Turso, a refusing-free fake Gemini and local sites."""

    limits = {}

    async def asyncSetUp(self):
        self.fake = FakeTurso()
        self.store = make_store(self.fake)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "workspaces"
        self.site = Site()
        await self.site.server.start_server()
        self.addAsyncCleanup(self.site.server.close)
        for name in ("a.test", "b.test"):
            self.site.routes[f"{name}/"] = html(
                "Home", "".join(f"<p>{line}</p>" for line in HOME.splitlines()),
                links=["/about"])
            self.site.routes[f"{name}/about"] = html("About", "<p>Acme Parcel story.</p>")
        await super().asyncSetUp()
        self.cookies: dict[str, dict] = {}
        self.current = "first"

    async def start(self, **options):
        port = self.site.server.port
        options.setdefault("public", public_config(**self.limits))
        options.setdefault("snapshots", self.store)
        options.setdefault("workspaces_root", self.root)
        options.setdefault("collector_options", {
            "delay": 0, "resolver": LocalResolver(),
            "policy": SafetyPolicy(test_exceptions=frozenset({("127.0.0.1", port)}))})
        await super().start(**options)
        self.app[PERSIST_KEY].delay = 0

    def url(self, name):
        return f"http://{name}:{self.site.server.port}/"

    def visitor(self, name):
        """Switch to another browser (its own cookies)."""
        jar = self.client.session.cookie_jar
        self.cookies[self.current] = {c.key: c.value for c in jar}
        jar.clear()
        jar.update_cookies(self.cookies.get(name, {}))
        self.current = name

    async def get(self, path, status=200, **headers):
        response = await self.client.get(path, headers={"Host": HOST, **headers},
                                         allow_redirects=False)
        self.assertEqual(response.status, status, path)
        return await response.text()

    async def post(self, path, data, **options):
        headers = {"Host": HOST, **options.pop("headers", {})}
        return await super().post(path, data, headers=headers, **options)

    async def finish_job(self, response):
        self.assertEqual(response.status, 303, await response.text())
        job_url = response.headers["Location"]
        for _ in range(300):
            reply = await self.client.get(f"{job_url}/status", headers={"Host": HOST})
            state = await reply.json()
            if state["status"] != "running":
                return state
            await asyncio.sleep(0.02)
        self.fail("job did not finish")

    async def collect(self, name):
        return await self.finish_job(await self.post("/collect", {"url": self.url(name)}))

    async def analyze(self, domain):
        html_text = await self.get(f"/c/{domain}/analyze")
        form = dict(re.findall(r'name="(payload|nonce|run|step)" value="([^"]*)"', html_text))
        return await self.post(f"/c/{domain}/analyze",
                               {**form, "consent": "send-one-request", "eligible": "yes"})

    async def sign_in(self):
        response = await self.post("/owner", {"code": CODE})
        self.assertEqual(response.status, 303)
        cookie = response.cookies[OWNER_COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.client.session.cookie_jar.update_cookies({OWNER_COOKIE: cookie.value})


class TestPublicVisitorJourney(PublicCase):

    async def test_two_companies_analyzed_compared_and_exported_without_sign_in(self):
        html_text = await self.get("/research")
        self.assertIn("Public demo", html_text)
        self.assertNotIn("Owner sign-in", html_text)
        self.assertNotIn('href="/settings"', html_text)
        for name in ("a.test", "b.test"):
            state = await self.collect(name)
            self.assertEqual(state["status"], "done", state)
        for name in ("a.test", "b.test"):
            state = await self.finish_job(await self.analyze(name))
            self.assertEqual(state["status"], "done", state)
        self.assertEqual(self.built, 2)
        html_text = await self.get("/c/a.test/evidence")
        self.assertIn('action="/review"', html_text)
        claim_id = re.search(r'name="claim" value="(\d+)"', html_text).group(1)
        response = await self.post("/review", {"claim": claim_id, "decision": "approve",
                                               "back": "/c/a.test/evidence"})
        self.assertEqual(response.status, 303)
        html_text = await self.get("/compare?a=a.test&b=b.test")
        self.assertNotIn("must be collected first", html_text)
        for kind in ("json", "csv.zip", "html"):
            response = await self.client.get(f"/export/a.test.{kind}", headers={"Host": HOST})
            self.assertEqual(response.status, 200, kind)
            self.assertGreater(len(await response.read()), 100)
        # Saved copies reach Turso: one workspace plus the shared limits.
        await self.app[PERSIST_KEY].flush()
        names = {row[0] for row in self.fake.database.execute(
            "SELECT DISTINCT name FROM bizlens_files WHERE complete = 1")}
        self.assertEqual(len([n for n in names if n.startswith("w-")]), 1)
        self.assertIn("control", names)
        self.assertNotIn("main", names)
        self.assertFalse(Path(self.path).with_name("never-used").exists())

    async def test_visitors_cannot_see_or_change_each_others_research(self):
        await self.collect("a.test")
        self.assertIn("a.test", await self.get("/research"))
        job_url = "/jobs/1"
        self.visitor("second")
        html_text = await self.get("/research")
        self.assertNotIn("a.test", html_text)
        await self.get("/c/a.test/overview", 404)
        await self.get("/export/a.test.json", 404)
        await self.get(job_url, 404)
        response = await self.post("/c/a.test/competitors", {"name": "Rival"})
        self.assertEqual(response.status, 404)
        self.visitor("first")
        self.assertIn("a.test", await self.get("/research"))

    async def test_a_forged_or_missing_cookie_gets_an_empty_workspace(self):
        await self.collect("a.test")
        self.client.session.cookie_jar.clear()
        self.client.session.cookie_jar.update_cookies(
            {"bizlens_workspace": "AAAAAAAAAAAAAAAAAAAAAA.forged"})
        self.assertNotIn("a.test", await self.get("/research"))

    async def test_the_owner_database_is_never_opened(self):
        before = Path(self.path).read_bytes()
        await self.collect("a.test")
        self.assertEqual(Path(self.path).read_bytes(), before)
        self.assertNotIn("acme.test", await self.get("/research"))

    async def test_research_survives_a_restart_with_an_empty_disk(self):
        await self.collect("a.test")
        await self.app[PERSIST_KEY].flush()
        cookies = {c.key: c.value for c in self.client.session.cookie_jar}
        shutil.rmtree(self.root)                       # Render wipes the disk
        self.store = make_store(self.fake)             # a new process
        await self.start()
        self.client.session.cookie_jar.update_cookies(cookies)   # same browser
        self.assertIn("a.test", await self.get("/research"))

    async def test_only_the_public_host_is_answered(self):
        await self.get("/research")
        self.assertEqual((await self.client.get("/research")).status, 403)
        response = await self.client.get("/healthz", headers={"Host": "10.0.0.5:10000"})
        self.assertEqual(response.status, 200)

    async def test_guide_sample_and_privacy_pages(self):
        guide = await self.get("/guide")
        self.assertIn("SAMPLE — FICTIONAL", guide)
        self.assertIn("never stored or compared", guide)
        privacy = await self.get("/privacy")
        for words in ("workspace cookie", "keyed hash", "Google Gemini", "Turso", "18 or older"):
            self.assertIn(words, privacy)
        self.assertNotIn("Example Company", await self.get("/research"))

    async def test_settings_are_owner_only(self):
        await self.get("/settings", 403)
        self.assertEqual((await self.post("/owner", {"code": "wrong"})).status, 403)
        await self.sign_in()
        html_text = await self.get("/settings")
        self.assertIn("Shared AI requests", html_text)
        self.assertNotIn(CODE, html_text)
        self.assertNotIn(SECRET, html_text)

    async def test_sign_in_attempts_are_limited(self):
        statuses = [(await self.post("/owner", {"code": "nope"})).status for _ in range(6)]
        self.assertEqual(statuses, [403] * 5 + [429])

    async def test_ai_needs_the_eligibility_confirmation(self):
        await self.collect("a.test")
        html_text = await self.get("/c/a.test/analyze")
        self.assertIn("not in the European Economic Area", html_text)
        form = dict(re.findall(r'name="(payload|nonce|run|step)" value="([^"]*)"', html_text))
        response = await self.post("/c/a.test/analyze", {**form, "consent": "send-one-request"})
        self.assertEqual(response.status, 400)
        self.assertEqual(self.built, 0)

    async def test_same_collection_is_not_analyzed_twice_by_visitors(self):
        await self.collect("a.test")
        await self.finish_job(await self.analyze("a.test"))
        response = await self.analyze("a.test")
        self.assertEqual(response.status, 409)
        self.assertEqual(self.built, 1)

    async def test_paused_saving_refuses_changes_but_keeps_reading(self):
        await self.collect("a.test")
        self.store.paused = "A plan limit was reached."
        self.assertIn("Saving is paused", await self.get("/research"))
        response = await self.post("/collect", {"url": self.url("b.test")})
        self.assertEqual(response.status, 503)
        await self.get("/export/a.test.json")

    async def test_secrets_never_reach_the_browser(self):
        await self.collect("a.test")
        for path in ("/research", "/c/a.test/analyze", "/guide", "/privacy", "/owner"):
            text = await self.get(path)
            for secret in (SECRET, CODE, TOKEN, GEMINI_KEY):
                self.assertNotIn(secret, text, path)


class TestPublicLimits(PublicCase):
    limits = {"gemini_per_visitor_day": 1, "collect_per_visitor_hour": 2, "max_pages": 1}

    async def test_visitor_limits(self):
        state = await self.collect("a.test")
        self.assertEqual(state["pages"], 1)
        await self.collect("b.test")
        response = await self.post("/collect", {"url": self.url("a.test")})
        self.assertEqual(response.status, 429)
        self.assertIn("2 websites an hour", await response.text())
        await self.finish_job(await self.analyze("a.test"))
        response = await self.analyze("b.test")
        self.assertEqual(response.status, 429)
        self.assertEqual(self.built, 1)

    async def test_google_quota_error_pauses_ai_for_everyone(self):
        await self.collect("a.test")
        self.provider = FakeProvider(QuotaExceededError("Gemini free-tier limit reached."))
        state = await self.finish_job(await self.analyze("a.test"))
        self.assertEqual(state["status"], "failed")
        self.visitor("second")
        await self.collect("b.test")
        response = await self.analyze("b.test")
        self.assertEqual(response.status, 429)
        self.assertIn("paused", await response.text())


class TestEmptyTursoStart(unittest.TestCase):
    """The public site starts from an empty Turso database."""

    def test_first_start_initialises_nothing_but_empty_tables(self):
        fake = FakeTurso()
        store = make_store(fake)
        status = store.status()                       # what turso-status runs
        self.assertEqual((status["snapshots"], status["files"], status["latest"]), (0, 0, None))
        with tempfile.TemporaryDirectory() as folder:
            control = Path(folder) / "control.db"
            self.assertIn("no snapshot", store.restore(control, "control"))
            self.assertFalse(control.exists())
        tables = {row[0] for row in fake.database.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(tables, {"bizlens_files", "bizlens_file_chunks", "bizlens_usage"})
        self.assertEqual(fake.database.execute(
            "SELECT count(*) FROM bizlens_files").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
