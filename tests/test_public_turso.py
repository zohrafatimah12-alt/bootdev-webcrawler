"""Turso snapshots and public mode. No network: Turso is a fake in memory."""

import asyncio
import base64
import hmac
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from multidict import CIMultiDict

from bizlens import db, turso
from bizlens.analysis.provider import QuotaExceededError
from bizlens.safety import SafetyPolicy
from bizlens.web.app import PERSIST_KEY, QUOTA_KEY, WORKSPACES_KEY, run_retention
from bizlens.web.public import OWNER_COOKIE, PublicConfig, RateLimiter
from bizlens.web.quota import Limits, Quota
from bizlens.web.security import CSRF_KEY, PROXY_KEY
from bizlens.web.signed import signature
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
        self.lock = threading.RLock()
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
        if kind == "blob":     # like libsql: padding is optional on the way in
            text = arg["base64"].rstrip("=")
            return base64.b64decode(text + "=" * (-len(text) % 4))
        return arg["value"]

    @staticmethod
    def _encode(value):
        if value is None:
            return {"type": "null"}
        if isinstance(value, bytes):     # like libsql (STANDARD_NO_PAD): no "=" padding
            return {"type": "blob", "base64": base64.b64encode(value).decode().rstrip("=")}
        if isinstance(value, int):
            return {"type": "integer", "value": str(value)}
        return {"type": "text", "value": str(value)}

    def post(self, url, json, timeout, headers):
        with self.lock:                  # one request at a time, like a server
            return self._post(url, json, timeout, headers)

    def _post(self, url, json, timeout, headers):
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

    def test_multi_chunk_snapshot_survives_unpadded_base64(self):
        # Random bytes do not compress, so this spans several 256 KiB chunks
        # whose Base64 needs padding that Turso leaves out.
        connection = sqlite3.connect(self.local)
        connection.execute("CREATE TABLE filler (data BLOB)")
        connection.execute("INSERT INTO filler VALUES (?)", (os.urandom(700_000),))
        connection.commit()
        connection.close()
        self.upload_local()
        chunks = self.fake.database.execute(
            "SELECT length(data) FROM bizlens_file_chunks ORDER BY n").fetchall()
        self.assertGreater(len(chunks), 2)
        self.assertTrue(any(size % 3 for (size,) in chunks))
        restored = self.folder / "after-restart.db"
        self.assertIn("Restored snapshot", make_store(self.fake).restore(restored))
        self.assertEqual(restored.read_bytes(), turso.serialize(self.local)[0])

    def test_blob_values_decode_with_or_without_padding(self):
        for size in (0, 1, 2, 3, 4, turso.CHUNK_BYTES, turso.CHUNK_BYTES + 1):
            data = os.urandom(size)
            padded = base64.b64encode(data).decode()
            for text in (padded, padded.rstrip("=")):
                with self.subTest(size=size, padded=text == padded):
                    self.assertEqual(turso._value({"type": "blob", "base64": text}), data)

    def test_malformed_blob_is_a_turso_error_and_writes_nothing(self):
        self.upload_local()
        original = FakeTurso._encode
        damaged = staticmethod(lambda value: {"type": "blob", "base64": "abc!"}
                               if isinstance(value, bytes) else original(value))
        restored = self.folder / "never.db"
        with mock.patch.object(FakeTurso, "_encode", damaged):
            with self.assertRaisesRegex(turso.TursoError, "unreadable reply"):
                make_store(self.fake).restore(restored)
        self.assertFalse(restored.exists())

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


BACKEND = "bizlens-backend.containers.snapdeploy.app"
PROXY = "proxy-secret-for-tests-0123456789-abcdef"


def public_config(**limits):
    return PublicConfig(HOST, CODE, SECRET.encode(), Limits(**limits), PROXY,
                        frozenset({BACKEND}))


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
        tampered = value[:-1] + ("1" if value[-1] == "0" else "0")
        self.assertFalse(config.session_valid(tampered))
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


async def sign_like_the_front_end(request, handler):
    """Stands in for frontend/middleware.js (which tests/test_frontend.py runs)."""
    country = request.headers.pop("X-Test-Country", None)
    if country is not None:
        address = request.headers.pop("X-Test-Visitor")
        request.headers.update(signed_headers(
            request.method, request.url.raw_path_qs,
            request.body if isinstance(request.body, bytes) else await request.body.as_bytes(),
            country=country, address=address))
    return await handler(request)


def signed_headers(method, path, body=b"", *, country="IN", address="203.0.113.7",
                   secret=None, host=None, at=None, nonce=None) -> dict:
    secret, host = secret or PROXY, host or HOST
    timestamp = str(int(time.time() if at is None else at))
    nonce = nonce or secrets.token_urlsafe(18)
    visitor = hmac.new(secret.encode(), f"visitor:{address}".encode(), "sha256").hexdigest()[:32]
    return {"X-BizLens-Timestamp": timestamp, "X-BizLens-Nonce": nonce,
            "X-BizLens-Country": country, "X-BizLens-Visitor": visitor,
            "X-BizLens-Signature": signature(secret, method, path, host, timestamp, nonce,
                                             country, visitor, body)}


class PublicCase(WebCase):
    """A public site with a fake Turso, a refusing-free fake Gemini and local sites."""

    limits = {}
    keep = 0                      # BIZLENS_SNAPSHOT_KEEP

    async def asyncSetUp(self):
        self.fake = FakeTurso()
        self.store = make_store(self.fake, self.keep)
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

    country = "IN"                     # what Vercel reports for the visitor
    address = "203.0.113.7"
    client_options = {"middlewares": (sign_like_the_front_end,)}

    def via_proxy(self):
        """A request forwarded by the front end (signed just before it is sent)."""
        return {"Host": BACKEND, "X-Test-Country": self.country,
                "X-Test-Visitor": self.address}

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
        response = await self.client.get(path, headers={**self.via_proxy(), **headers},
                                         allow_redirects=False)
        self.assertEqual(response.status, status, path)
        return await response.text()

    async def post(self, path, data, **options):
        headers = {**self.via_proxy(), **options.pop("headers", {})}
        return await super().post(path, data, headers=headers, **options)

    async def finish_job(self, response):
        self.assertEqual(response.status, 303, await response.text())
        job_url = response.headers["Location"]
        for _ in range(300):
            reply = await self.client.get(f"{job_url}/status", headers=self.via_proxy())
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
            response = await self.client.get(f"/export/a.test.{kind}", headers=self.via_proxy())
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

    async def test_requests_must_come_through_the_proxy(self):
        direct = {"Host": BACKEND}
        old_scheme = {**direct, "X-Forwarded-Host": HOST, "X-BizLens-Proxy": PROXY,
                      "X-Vercel-IP-Country": "IN"}           # the bearer secret is gone
        good = signed_headers("GET", "/research")
        cases = {
            "unsigned": direct, "old static secret": old_scheme,
            "visitor headers": {**direct, "X-Forwarded-For": "8.8.8.8",
                                "CF-Connecting-IP": "8.8.8.8", "Forwarded": "for=8.8.8.8"},
            "wrong secret": {**direct, **signed_headers("GET", "/research", secret="x" * 40)},
            "other public host": {**direct, **signed_headers("GET", "/research",
                                                             host="evil.example")},
            "signed for another path": {**direct, **signed_headers("GET", "/reports")},
            "signed for another method": {**direct, **signed_headers("HEAD", "/research")},
            "country changed": {**direct, **good, "X-BizLens-Country": "US"},
            "visitor changed": {**direct, **good, "X-BizLens-Visitor": "0" * 32},
            "stale": {**direct, **signed_headers("GET", "/research", at=time.time() - 120)},
            "future": {**direct, **signed_headers("GET", "/research", at=time.time() + 120)},
            "bad country": {**direct, **signed_headers("GET", "/research", country="in")},
            "short nonce": {**direct, **signed_headers("GET", "/research", nonce="a")},
            "signature missing": {**direct, **{k: v for k, v in good.items()
                                               if k != "X-BizLens-Signature"}},
            "wrong server name": {**signed_headers("GET", "/research"), "Host": "evil.example"},
        }
        for name, headers in cases.items():
            with self.subTest(name):
                response = await self.client.get("/research", headers=headers)
                self.assertEqual(response.status, 403)
        repeated = CIMultiDict({**direct, **signed_headers("GET", "/research")})
        repeated.add("X-BizLens-Country", "IN")
        self.assertEqual((await self.client.get("/research", headers=repeated)).status, 403)
        response = await self.post("/collect", {"url": self.url("a.test")},
                                   headers={"Origin": "https://evil.example"})
        self.assertEqual(response.status, 403)
        response = await self.post("/collect", {"url": self.url("a.test")},
                                   headers={"Origin": f"https://{HOST}"})
        self.assertEqual(response.status, 303)

    async def test_a_signed_request_cannot_be_replayed_or_altered(self):
        headers = {"Host": BACKEND, **signed_headers("GET", "/research?x=1")}
        self.assertEqual((await self.client.get("/research?x=1", headers=headers)).status, 200)
        self.assertEqual((await self.client.get("/research?x=1", headers=headers)).status, 403)
        self.assertEqual((await self.client.get("/research?x=2", headers={
            "Host": BACKEND, **signed_headers("GET", "/research?x=1")})).status, 403)
        form = {"Host": BACKEND, "Content-Type": "application/x-www-form-urlencoded"}
        body = f"csrf={self.app[CSRF_KEY]}&url=x".encode()
        response = await self.client.post("/collect", data=body + b"&extra=1", headers={
            **form, **signed_headers("POST", "/collect", body)})
        self.assertEqual(response.status, 403)
        # Changes signed before this server started are refused (the nonce
        # memory is new after a restart).
        self.app[PROXY_KEY].started = time.time() + 30
        response = await self.client.post("/collect", data=body, headers={
            **form, **signed_headers("POST", "/collect", body)})
        self.assertEqual(response.status, 403)

    async def test_health_checks_need_no_signature(self):
        for path in ("/healthz", "/"):
            response = await self.client.get(path, headers={"Host": "10.0.0.5:8000"})
            self.assertEqual(response.status, 200, path)

    async def test_visitor_address_comes_from_the_proxy_only(self):
        seen = []
        original = Workspaces.visitor_hash
        with mock.patch.object(Workspaces, "visitor_hash", autospec=True,
                               side_effect=lambda w, a: seen.append(a) or original(w, a)):
            await self.collect("a.test")
        expected = signed_headers("GET", "/", address=self.address)["X-BizLens-Visitor"]
        self.assertEqual(set(seen), {"proxy:" + expected})

    async def test_ai_is_refused_outside_free_tier_regions(self):
        await self.collect("a.test")
        for country in ("DE", "GB", "CH", "NO", "CN", ""):
            with self.subTest(country=country):
                self.country = country
                page = await self.get("/c/a.test/analyze")
                self.assertIn("not available in the EEA", page)
                response = await self.post("/c/a.test/analyze", {
                    "run": "1", "step": "profile", "payload": "0" * 64, "nonce": "x",
                    "consent": "send-one-request", "eligible": "yes"})
                self.assertEqual(response.status, 403)
                self.assertIn("not available in the EEA", await response.text())
        self.assertEqual(self.provider.calls, [])                    # nothing sent
        self.country = "IN"
        response = await self.analyze("a.test")
        self.assertEqual(response.status, 303)

    async def test_pages_are_never_cached_by_shared_caches(self):
        response = await self.client.get("/research", headers=self.via_proxy())
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertIn("Cookie", response.headers["Vary"])

    async def test_forms_keep_working_after_a_restart(self):
        token = self.app[CSRF_KEY]
        await self.start()
        self.assertEqual(self.app[CSRF_KEY], token)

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


class TestRetention(PublicCase):
    """30-day workspace retention and the 3-copy limit in Turso."""

    keep = 3

    def workspace(self):
        value = next(c.value for c in self.client.session.cookie_jar
                     if c.key == "bizlens_workspace")
        return value.split(".", 1)[0]

    def copies(self, name):
        return [row[0] for row in self.fake.database.execute(
            "SELECT id FROM bizlens_files WHERE name = ? ORDER BY id", (name,))]

    def make_old(self, workspace, days):
        """Pretend a workspace was last used `days` days ago, everywhere."""
        moment = datetime.now(timezone.utc) - timedelta(days=days)
        connection = sqlite3.connect(self.app[QUOTA_KEY].path)
        with connection:
            connection.execute("UPDATE activity SET last_seen = ? WHERE workspace = ?",
                               (moment.strftime("%Y-%m-%d"), workspace))
        connection.close()
        path = self.app[WORKSPACES_KEY].path(workspace)
        os.utime(path, (moment.timestamp(), moment.timestamp()))
        with self.fake.lock:
            self.fake.database.execute("UPDATE bizlens_files SET created_at = ? WHERE name = ?",
                                       (moment.isoformat(timespec="seconds"),
                                        f"w-{workspace}"))
            self.fake.database.commit()
        self.app[WORKSPACES_KEY].used_on.pop(workspace, None)   # a new process

    async def two_visitors(self):
        await self.collect("a.test")
        old = self.workspace()
        self.visitor("second")
        await self.collect("b.test")
        recent = self.workspace()
        await self.app[PERSIST_KEY].flush()
        return old, recent

    async def test_activity_is_recorded_once_a_day(self):
        await self.collect("a.test")
        workspace = self.workspace()
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.assertEqual(self.app[QUOTA_KEY].last_seen(), {workspace: today})
        self.assertFalse(self.app[QUOTA_KEY].touch(workspace))      # no second write
        self.visitor("no-research")
        await self.get("/research")                                 # reading only
        self.assertEqual(list(self.app[QUOTA_KEY].last_seen()), [workspace])

    async def test_unused_workspaces_are_deleted_after_30_days_and_nothing_else(self):
        before = Path(self.path).read_bytes()
        old, recent = await self.two_visitors()
        self.make_old(old, 31)
        self.make_old(recent, 29)
        self.assertEqual(await run_retention(self.app), [old])
        spaces = self.app[WORKSPACES_KEY]
        self.assertFalse(spaces.path(old).exists())
        self.assertEqual(self.copies(f"w-{old}"), [])
        self.assertTrue(spaces.path(recent).exists())
        self.assertTrue(self.copies(f"w-{recent}"))
        self.assertTrue(self.app[QUOTA_KEY].path.exists())
        self.assertTrue(spaces.template.exists())
        self.assertNotIn(old, self.app[QUOTA_KEY].last_seen())
        await self.app[PERSIST_KEY].flush()
        self.assertTrue(self.copies("control"))                      # shared limits kept
        self.assertEqual(Path(self.path).read_bytes(), before)      # owner database
        self.assertIn("b.test", await self.get("/research"))       # second visitor
        self.visitor("first")
        self.assertNotIn("a.test", await self.get("/research"))    # deleted: empty

    async def test_a_returning_visitor_is_never_deleted(self):
        old, _ = await self.two_visitors()
        self.make_old(old, 40)
        self.visitor("first")
        self.assertIn("a.test", await self.get("/research"))       # back today
        self.assertEqual(await run_retention(self.app), [])
        self.assertTrue(self.app[WORKSPACES_KEY].path(old).exists())

    async def test_running_jobs_and_unsaved_changes_are_kept(self):
        old, _ = await self.two_visitors()
        self.make_old(old, 40)
        spaces = self.app[WORKSPACES_KEY]
        self.assertEqual(await spaces.cleanup(self.app[QUOTA_KEY], 30,
                                              keep=frozenset({old})), [])
        with mock.patch.object(self.app[PERSIST_KEY], "pending",
                               return_value={f"w-{old}"}):
            self.assertEqual(await run_retention(self.app), [])
        self.assertTrue(spaces.path(old).exists())

    async def test_old_usage_events_are_deleted_and_the_month_is_kept(self):
        quota = self.app[QUOTA_KEY]
        now = datetime.now(timezone.utc)
        quota.record("gemini", "w", "v", now=now - timedelta(days=41))
        quota.record("gemini", "w", "v", now=now - timedelta(days=30))
        self.assertEqual(quota.prune_events(now=now), 1)
        self.assertEqual(quota.prune_events(now=now), 0)
        await run_retention(self.app)
        self.assertIn("deleted automatically", await self.get("/privacy"))
        self.assertIn("30 days", await self.get("/privacy"))

    async def test_retention_is_never_shorter_than_seven_days(self):
        old, _ = await self.two_visitors()
        self.make_old(old, 5)
        self.assertEqual(await self.app[WORKSPACES_KEY].cleanup(self.app[QUOTA_KEY], 1), [])
        limits = Limits.from_environment({"BIZLENS_LIMIT_RETENTION_DAYS": "0"})
        self.assertEqual(limits.retention_days, 7)
        self.assertEqual(Limits().retention_days, 30)

    async def test_paused_saving_stops_retention(self):
        old, _ = await self.two_visitors()
        self.make_old(old, 40)
        self.store.paused = "Turso limit reached."
        self.assertEqual(await run_retention(self.app), [])
        self.assertTrue(self.app[WORKSPACES_KEY].path(old).exists())
        self.assertTrue(self.copies(f"w-{old}"))

    async def test_only_three_copies_of_each_workspace_are_kept(self):
        await self.collect("a.test")
        workspace = self.workspace()
        for name in ("Rival One", "Rival Two", "Rival Three", "Rival Four"):
            await self.app[PERSIST_KEY].flush()
            response = await self.post("/c/a.test/competitors", {"name": name})
            self.assertLess(response.status, 400)
        await self.app[PERSIST_KEY].flush()
        copies = self.copies(f"w-{workspace}")
        self.assertEqual(len(copies), 3)
        chunks = {row[0] for row in self.fake.database.execute(
            "SELECT DISTINCT file_id FROM bizlens_file_chunks")}
        self.assertTrue(set(copies) <= chunks)
        self.assertFalse(chunks - {row[0] for row in self.fake.database.execute(
            "SELECT id FROM bizlens_files")})                       # no orphan chunks
        cookies = {c.key: c.value for c in self.client.session.cookie_jar}
        shutil.rmtree(self.root)                                     # restart
        self.store = make_store(self.fake, keep=3)
        await self.start()
        self.client.session.cookie_jar.update_cookies(cookies)
        self.assertIn("Rival Four", await self.get("/c/a.test/competitors"))


class TestRetentionSafety(unittest.TestCase):

    def test_flush_waits_for_a_save_already_under_way(self):
        from bizlens.web.persist import Persister

        class SlowStore:
            paused = ""
            saved = []

            def save(self, path, name):
                time.sleep(0.2)
                self.saved.append(name)
                return "saved"

        async def scenario():
            persister = Persister(SlowStore(), delay=0)
            persister.schedule("w-x", "x.db")
            await asyncio.sleep(0.05)              # the save has started
            await persister.flush()
            return list(persister.store.saved)     # copied when flush returns
        self.assertEqual(asyncio.run(scenario()), ["w-x"])

    def test_only_workspace_copies_can_be_deleted(self):
        fake = FakeTurso()
        store = make_store(fake, keep=3)
        with tempfile.TemporaryDirectory() as folder:
            local = Path(folder) / "x.db"
            db.connect(local).close()
            for name in ("main", "control"):
                store.restore(Path(folder) / f"{name}-r.db", name)
                store.save(local, name)
            for name in ("main", "control", "w-short", "w-../../etc/passwd-aaaaaaaa",
                         "x-AAAAAAAAAAAAAAAAAAAAAA", ""):
                with self.subTest(name=name), self.assertRaises(turso.TursoError):
                    store.delete_file(name)
            self.assertEqual(fake.database.execute(
                "SELECT count(*) FROM bizlens_files").fetchone()[0], 2)

    def test_cleanup_ignores_files_that_are_not_workspaces(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            spaces = Workspaces(root, b"k" * 32)
            quota = Quota(root / "control.db", Limits())
            old = time.time() - 90 * 86400
            for name in ("bizlens.db", "w-short.db", "notes.txt", "control.db"):
                if name != "control.db":
                    (root / name).write_bytes(b"keep")
                os.utime(root / name, (old, old))
            os.utime(spaces.template, (old, old))
            deleted = asyncio.run(spaces.cleanup(quota, 30))
            self.assertEqual(deleted, [])
            for name in ("bizlens.db", "control.db", "w-short.db", "notes.txt",
                         "empty-template.db"):
                self.assertTrue((root / name).exists(), name)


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


class TestRequestLimits(PublicCase):
    limits = {"requests_per_visitor_minute": 3, "requests_per_minute": 5}

    async def test_per_visitor_and_site_wide(self):
        for _ in range(3):
            await self.get("/research")
        await self.get("/research", 429)
        self.address = "203.0.113.99"
        await self.get("/research")
        await self.get("/research")
        await self.get("/research", 429)                 # the whole site's limit
        response = await self.client.get("/research", headers={"Host": BACKEND})
        self.assertEqual(response.status, 403)           # unsigned never counts


if __name__ == "__main__":
    unittest.main()
