"""Single-container deployment (SnapDeploy): country table, forwarded
addresses, start-up without Turso, shutdown saving and the Dockerfile.
No network: DB-IP downloads and Turso are faked."""

import asyncio
import gzip
import io
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from bizlens import geoip, turso
from bizlens.web import app as app_module
from bizlens.web.app import PERSIST_KEY
from bizlens.web.public import PublicConfig
from bizlens.web.quota import Limits
from tests.test_public_turso import CODE, HOST, SECRET, FakeTurso, PublicCase, make_store

ROOT = Path(__file__).resolve().parent.parent
# Documentation ranges stand in for real countries in these tests.
ROWS = [
    ("203.0.113.0", "203.0.113.127", "IN"),
    ("203.0.113.128", "203.0.113.255", "IN"),        # merged with the row above
    ("198.51.100.0", "198.51.100.255", "DE"),
    ("192.0.2.0", "192.0.2.255", "US"),
    ("100.64.0.0", "100.64.0.255", "ZZ"),            # unknown: dropped
    ("2001:db8::", "2001:db8:ffff:ffff:ffff:ffff:ffff:ffff", "JP"),
    ("garbage", "203.0.113.9", "IN"),                # malformed: dropped
]


def make_table(folder: Path) -> Path:
    out = folder / "country.bin"
    geoip.write_table(geoip.build_ranges(ROWS), out, "fixture.csv.gz")
    return out


class TestCountryTable(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.table = geoip.CountryTable.load(make_table(self.folder))

    def test_lookups(self):
        cases = {"203.0.113.1": "IN", "203.0.113.200": "IN", "198.51.100.7": "DE",
                 "192.0.2.255": "US", "::ffff:198.51.100.7": "DE", "2001:db8::1": "JP",
                 "100.64.0.1": "", "10.0.0.1": "", "8.8.8.8": "", "not an ip": "",
                 "": "", "203.0.114.0": ""}
        for address, country in cases.items():
            with self.subTest(address=address):
                self.assertEqual(self.table.country(address), country)
        self.assertEqual(len(self.table), 4)                 # IN rows merged, junk dropped
        self.assertEqual(self.table.meta["licence"], "CC BY 4.0")

    def test_table_is_readable_by_the_runtime_user(self):
        # Built as root in the image, read as the unprivileged "bizlens" user.
        mode = stat.S_IMODE(make_table(self.folder).stat().st_mode)
        self.assertEqual(mode, 0o644)

    def test_damaged_tables_are_refused(self):
        path = make_table(self.folder)
        path.write_bytes(path.read_bytes()[:-3])
        with self.assertRaises(ValueError):
            geoip.CountryTable.load(path)
        path.write_bytes(b"not a table")
        with self.assertRaises(ValueError):
            geoip.CountryTable.load(path)

    def test_a_small_download_is_refused(self):
        source = self.folder / "tiny.csv.gz"
        source.write_bytes(gzip.compress(b"8.8.8.0,8.8.8.255,US\n"))
        with self.assertRaises(ValueError):
            geoip.build(source, self.folder / "out.bin")

    def test_fetch_falls_back_to_last_month_and_never_uses_the_network(self):
        body = "".join(f"10.{i // 256}.{i % 256}.0,10.{i // 256}.{i % 256}.255,"
                       f"{'IN' if i % 2 else 'US'}\n" for i in range(60_000))
        packed = gzip.compress(body.encode())
        asked = []

        class Reply:
            def __init__(self, status):
                self.status_code = status

            def iter_content(self, size):
                yield from (packed[i:i + size] for i in range(0, len(packed), size))

        class Session:
            def get(self, url, timeout, stream):
                asked.append(url)
                return Reply(404 if "2026-12" in url else 200)

        out = self.folder / "fetched.bin"
        message = geoip.fetch(out, Session(), today=date(2026, 12, 1))
        self.assertIn("2026-11", message)
        self.assertEqual([u.rsplit("/", 1)[1] for u in asked],
                         ["dbip-country-lite-2026-12.csv.gz",
                          "dbip-country-lite-2026-11.csv.gz"])
        self.assertTrue(all(u.startswith("https://download.db-ip.com/") for u in asked))
        self.assertEqual(geoip.CountryTable.load(out).country("10.0.1.9"), "IN")
        self.assertEqual(geoip._months(date(2027, 1, 5)), ["2027-01", "2026-12"])

        class Down:
            def get(self, url, timeout, stream):
                return Reply(503)
        with self.assertRaises(RuntimeError):
            geoip.fetch(self.folder / "none.bin", Down(), today=date(2026, 12, 1))
        self.assertFalse((self.folder / "none.bin").exists())


class ContainerCase(PublicCase):
    """The public site as SnapDeploy runs it: no front-end proxy, one trusted
    load balancer that appends the visitor address, and the DB-IP table."""

    hops = 1
    address = "203.0.113.7"                 # IN in the fixture table
    spoof = ""                               # what a visitor writes into the header

    async def start(self, **options):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        table = make_table(Path(folder.name))
        options.setdefault("public", PublicConfig(
            HOST, CODE, SECRET.encode(), Limits(**self.limits), forwarded_hops=self.hops,
            geoip_path=str(table)))
        await super().start(**options)

    def via_proxy(self):
        chain = f"{self.spoof}, {self.address}" if self.spoof else self.address
        return {"Host": HOST, "X-Forwarded-For": chain}


class TestContainerVisitors(ContainerCase):

    async def test_full_journey_without_a_front_end_proxy(self):
        await self.collect("a.test")
        response = await self.analyze("a.test")
        self.assertEqual(response.status, 303, await response.text())
        state = await self.finish_job(response)
        self.assertEqual(state["status"], "done", state)
        self.visitor("second")
        self.address = "203.0.113.50"
        self.assertNotIn("a.test", await self.get("/research"))   # isolation holds

    async def test_ai_follows_the_estimated_country_and_fails_closed(self):
        await self.collect("a.test")
        for address in ("198.51.100.9", "100.64.0.1", "10.1.2.3", "8.8.8.8"):
            with self.subTest(address=address):
                self.address = address
                response = await self.post("/c/a.test/analyze", {
                    "run": "1", "step": "profile", "payload": "0" * 64, "nonce": "x",
                    "consent": "send-one-request", "eligible": "yes"})
                self.assertEqual(response.status, 403)
        self.assertEqual(self.provider.calls, [])

    async def test_a_visitor_cannot_choose_their_address_or_country(self):
        await self.collect("a.test")
        self.address, self.spoof = "198.51.100.9", "203.0.113.7"   # DE, claims IN
        page = await self.get("/privacy")
        self.assertIn("<strong>DE</strong>", page)
        self.assertIn("not offered", page)
        response = await self.post("/c/a.test/analyze", {
            "run": "1", "step": "profile", "payload": "0" * 64, "nonce": "x",
            "consent": "send-one-request", "eligible": "yes"})
        self.assertEqual(response.status, 403)

    async def test_per_visitor_limits_use_the_appended_address(self):
        self.limits = {"collect_per_visitor_hour": 1}
        await self.start()
        await self.collect("a.test")
        self.visitor("second")                      # new browser, same address
        self.spoof = "192.0.2.1"                    # and a forged header
        response = await self.post("/collect", {"url": self.url("b.test")})
        self.assertEqual(response.status, 429)
        self.address = "203.0.113.99"               # a different visitor
        response = await self.post("/collect", {"url": self.url("b.test")})
        self.assertEqual(response.status, 303)

    async def test_privacy_page_shows_the_estimate_and_attribution(self):
        page = await self.get("/privacy")
        self.assertIn("<strong>IN</strong>", page)
        self.assertIn("AI analysis is offered", page)
        self.assertIn('href="https://db-ip.com"', page)
        self.assertIn("IP Geolocation by DB-IP", page)
        self.assertIn("creativecommons.org/licenses/by/4.0", page)
        self.assertIn("SnapDeploy", page)

    async def test_health_checks_work_on_any_host_name(self):
        for path in ("/", "/healthz"):
            response = await self.client.get(path, headers={"Host": "10.0.3.4:8000"})
            self.assertEqual(response.status, 200, path)
        response = await self.client.get("/research", headers={"Host": "10.0.3.4:8000"})
        self.assertEqual(response.status, 403)


class TestContainerWithoutTrustedHops(ContainerCase):
    hops = 0

    async def test_forwarded_headers_are_ignored_and_ai_is_refused(self):
        await self.collect("a.test")
        self.address = "203.0.113.7"
        page = await self.get("/privacy")
        self.assertIn("could not be estimated", page)              # socket is 127.0.0.1
        response = await self.post("/c/a.test/analyze", {
            "run": "1", "step": "profile", "payload": "0" * 64, "nonce": "x",
            "consent": "send-one-request", "eligible": "yes"})
        self.assertEqual(response.status, 403)


class TestContainerWithoutCountryTable(ContainerCase):

    async def start(self, **options):
        options["public"] = PublicConfig(HOST, CODE, SECRET.encode(), Limits(),
                                         forwarded_hops=1,
                                         geoip_path="/nonexistent/country.bin")
        await super().start(**options)

    async def test_missing_table_refuses_ai_but_the_site_works(self):
        await self.collect("a.test")
        self.assertIn("country table is not available", await self.get("/privacy"))
        page = await self.get("/c/a.test/analyze")
        self.assertIn("not available in the EEA", page)


class FailingClient:
    def __init__(self):
        self.settings = turso.TursoSettings("libsql://bizlens-me.turso.io", "t", True, 3)

    def run(self, statements):
        raise turso.TursoError("Turso could not be reached (archived database?).")


class TestStartWithoutTurso(ContainerCase):

    async def start(self, **options):
        options["snapshots"] = turso.SnapshotStore(FailingClient())
        await super().start(**options)

    async def test_site_starts_readable_and_refuses_changes(self):
        response = await self.client.get("/healthz", headers={"Host": HOST})
        self.assertEqual(response.status, 200)
        page = await self.get("/research")
        self.assertIn("Storage is unavailable", page)
        response = await self.post("/collect", {"url": self.url("a.test")})
        self.assertEqual(response.status, 503)
        self.assertEqual(list(self.root.glob("w-*.db")), [])     # nothing written


class TestWorkspaceRestoreFailure(ContainerCase):

    async def test_an_unreachable_copy_is_never_replaced_by_an_empty_one(self):
        await self.collect("a.test")
        await self.app[PERSIST_KEY].flush()
        copies = self.fake.database.execute(
            "SELECT id FROM bizlens_files WHERE name LIKE 'w-%'").fetchall()
        self.assertTrue(copies)
        cookies = {c.key: c.value for c in self.client.session.cookie_jar}
        for path in self.root.glob("w-*.db"):
            path.unlink()                                       # a restarted container
        self.store.base_ids.clear()
        with mock.patch.object(self.store, "restore",
                               side_effect=turso.TursoError("timed out")):
            self.client.session.cookie_jar.update_cookies(cookies)
            response = await self.post("/c/a.test/competitors", {"name": "Rival"})
            self.assertEqual(response.status, 503)
        self.assertEqual(list(self.root.glob("w-*.db")), [])
        self.assertEqual(self.fake.database.execute(
            "SELECT id FROM bizlens_files WHERE name LIKE 'w-%'").fetchall(), copies)


class TestShutdownSaving(ContainerCase):

    async def test_shutdown_saves_changes_that_were_still_waiting(self):
        self.app[PERSIST_KEY].delay = 3600                       # would never fire
        await self.collect("a.test")
        response = await self.post("/c/a.test/competitors", {"name": "Late Rival"})
        self.assertLess(response.status, 400)
        self.assertTrue(self.app[PERSIST_KEY].pending())
        cookies = {c.key: c.value for c in self.client.session.cookie_jar}
        await self.client.close()                               # runs on_shutdown
        self.assertFalse(self.app[PERSIST_KEY].pending())
        self.client = None
        self.store = make_store(self.fake, self.keep)           # a new container
        import shutil
        shutil.rmtree(self.root)
        await self.start()
        self.client.session.cookie_jar.update_cookies(cookies)   # same browser
        self.assertIn("Late Rival", await self.get("/c/a.test/competitors"))


class TestProcessSignals(unittest.TestCase):

    def test_sigterm_stops_the_server_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {"PATH": os.environ["PATH"], "HOME": folder, "PORT": "0",
                   "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
                   "BIZLENS_PUBLIC_HOST": HOST, "BIZLENS_OWNER_CODE": CODE,
                   "BIZLENS_SECRET_KEY": SECRET, "BIZLENS_PROXY_HOPS": "1",
                   "BIZLENS_WORKSPACES": str(Path(folder) / "ws"),
                   "BIZLENS_DB": str(Path(folder) / "never.db")}
            process = subprocess.Popen([sys.executable, "-m", "bizlens.web.app"],
                                       cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True)
            try:
                deadline = time.time() + 30
                output = ""
                while time.time() < deadline and "Running on" not in output:
                    line = process.stdout.readline()
                    if not line:
                        break
                    output += line
                self.assertIn("Running on", output)
                process.send_signal(signal.SIGTERM)
                self.assertEqual(process.wait(timeout=20), 0)
            finally:
                if process.poll() is None:
                    process.kill()
            self.assertFalse((Path(folder) / "never.db").exists())   # owner DB never made


class TestProductionStartup(unittest.TestCase):
    """What the container's CMD does with the Dockerfile's environment."""

    def run_main(self, extra):
        environment = {"BIZLENS_REQUIRE_PUBLIC": "1", "PORT": "8000",
                       "BIZLENS_GEOIP": "", **extra}
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(sys, "argv", ["bizlens.web.app"]), \
                mock.patch("bizlens.web.app.web.run_app") as run_app, \
                tempfile.TemporaryDirectory() as folder:
            os.environ["BIZLENS_WORKSPACES"] = str(Path(folder) / "ws")
            os.environ["BIZLENS_DB"] = str(Path(folder) / "never.db")
            app_module.main()
            self.assertFalse((Path(folder) / "never.db").exists())
        return run_app

    def test_public_mode_binds_all_interfaces_on_port_8000(self):
        run_app = self.run_main({"BIZLENS_PUBLIC_HOST": HOST, "BIZLENS_OWNER_CODE": CODE,
                                 "BIZLENS_SECRET_KEY": SECRET})
        run_app.assert_called_once()
        self.assertEqual(run_app.call_args.kwargs["host"], "0.0.0.0")
        self.assertEqual(run_app.call_args.kwargs["port"], 8000)

    def test_container_without_public_host_refuses_instead_of_binding_loopback(self):
        with self.assertRaises(SystemExit) as stopped:
            self.run_main({})
        self.assertIn("BIZLENS_PUBLIC_HOST is not set", str(stopped.exception.code))

    def test_dockerfile_requires_public_mode(self):
        self.assertIn("BIZLENS_REQUIRE_PUBLIC=1", (ROOT / "Dockerfile").read_text())


class TestDockerfile(unittest.TestCase):

    def setUp(self):
        self.dockerfile = (ROOT / "Dockerfile").read_text()
        self.ignore = (ROOT / ".dockerignore").read_text().split()

    def test_private_files_never_enter_the_image(self):
        for pattern in (".env", ".env.*", "data/", "*.db", ".git/", ".venv/"):
            self.assertIn(pattern, self.ignore)
        self.assertNotRegex(self.dockerfile, r"(?im)^(COPY|ADD)\s+\.\s")   # no "COPY . ."
        for word in ("GEMINI_API_KEY", "TURSO_AUTH_TOKEN", "BIZLENS_OWNER_CODE",
                     "BIZLENS_SECRET_KEY"):
            self.assertNotIn(word, self.dockerfile)

    def test_runtime_settings(self):
        self.assertIn('CMD ["/app/.venv/bin/python", "-m", "bizlens.web.app"]',
                      self.dockerfile)                                 # PID 1 gets SIGTERM
        self.assertRegex(self.dockerfile, r"(?m)^USER bizlens$")
        port = re.search(r"(?m)^EXPOSE (\d+)$", self.dockerfile).group(1)
        self.assertNotEqual(port, "9090")                              # SnapDeploy health port
        self.assertIn(f"PORT={port}", self.dockerfile)
        self.assertIn("uv sync --frozen --no-dev", self.dockerfile)
        self.assertIn("bizlens.geoip fetch", self.dockerfile)
        self.assertIn("BIZLENS_GEOIP=/app/geoip/country.bin", self.dockerfile)

    def test_job_page_polls_well_under_the_platform_rate_limit(self):
        script = (ROOT / "bizlens/web/static/js/dashboard.js").read_text()
        delays = [int(d) for d in re.findall(r"setTimeout\(poll, (\d+)\)", script)]
        self.assertTrue(delays and min(delays) >= 2000)                # <= 30 a minute


if __name__ == "__main__":
    unittest.main()
