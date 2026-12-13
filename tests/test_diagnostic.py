"""Owner-only proxy and country diagnostic. No network; addresses are invented
or documentation ranges, apart from public resolvers used as table checks."""

import re
import unittest
from html import unescape
from pathlib import Path

from multidict import CIMultiDict

from bizlens import geoip
from bizlens.web import diagnostic
from bizlens.web.app import PERSIST_KEY, PUBLIC_KEY, create_app
from bizlens.web.public import OWNER_COOKIE
from tests.test_deploy import ContainerCase, ROWS
from tests.test_public_turso import CODE, HOST

PATH = "/owner/network"
VISITOR = "93.184.216.34"          # "public" test addresses; never shown
EDGE = "104.26.14.122"             # inside Cloudflare's published ranges
EDGE6 = "2606:4700::6810:1"


def cells(page: str, heading: str) -> list[list[str]]:
    """Rows of the first table after `heading`."""
    body = page.split(heading, 1)[1].split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    return [[unescape(re.sub(r"<[^>]+>", "", c)).strip()
             for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]
            for row in re.findall(r"<tr>(.*?)</tr>", body, re.S)]


def fact(page: str, name: str) -> str:
    return unescape(re.search(rf"<dt>{name}</dt><dd>(.*?)</dd>", page, re.S).group(1)).strip()


class TestParsing(unittest.TestCase):

    def test_ports_brackets_and_malformed_values(self):
        cases = {"203.0.113.7": ("203.0.113.7", False), "203.0.113.7:5123": ("203.0.113.7", True),
                 "[2001:db8::1]:443": ("2001:db8::1", True), "[2001:db8::1]": ("2001:db8::1", False),
                 "2001:db8::1": ("2001:db8::1", False), "::ffff:8.8.8.8": ("8.8.8.8", False),
                 '"[2001:db8::2]:80"': ("2001:db8::2", True), "unknown": (None, False),
                 "999.1.1.1": (None, False), "<script>": (None, False), "": (None, False)}
        for raw, (address, port) in cases.items():
            with self.subTest(raw=raw):
                found, had_port = diagnostic.parse(raw)
                self.assertEqual((found and str(found), had_port), (address, port))

    def test_classification(self):
        for raw, expected in {"10.1.2.3": "private or internal", "127.0.0.1": "private or internal",
                              "100.64.0.1": "private or internal", "8.8.8.8": "public",
                              EDGE: "Cloudflare", EDGE6: "Cloudflare", "nonsense": "malformed",
                              diagnostic.MARKER: "test value"}.items():
            with self.subTest(raw=raw):
                self.assertEqual(diagnostic.kind(diagnostic.parse(raw)[0]), expected)


class DiagnosticCase(ContainerCase):

    async def sign_in(self):
        response = await self.post("/owner", {"code": CODE})
        self.assertEqual(response.status, 303)

    async def look(self, *lines, query="", **extra):
        headers = CIMultiDict({"Host": HOST, **extra})
        for line in lines:
            headers.add("X-Forwarded-For", line)
        response = await self.client.get(PATH + query, headers=headers)
        self.assertEqual(response.status, 200, await response.text())
        return await response.text()


class TestAccess(DiagnosticCase):

    async def assert_refused(self, status=403, method="GET", cookie=None):
        if cookie is not None:
            self.client.session.cookie_jar.update_cookies({OWNER_COOKIE: cookie})
        response = await self.client.request(method, PATH, headers=self.via_proxy())
        self.assertEqual(response.status, status)
        text = await response.text()
        self.assertNotIn("X-Forwarded-For entries", text)
        self.assertNotIn("Country table check", text)
        self.client.session.cookie_jar.clear()

    async def test_only_a_signed_in_owner_can_open_it(self):
        await self.assert_refused()
        await self.assert_refused(method="HEAD")
        await self.assert_refused(cookie="9999999999.forged")
        config = self.app[PUBLIC_KEY]
        await self.assert_refused(cookie=config.session_value(now=1))        # expired
        await self.sign_in()
        self.assertIn("Network diagnostic", await self.look(VISITOR))
        await self.post("/owner/sign-out", {})
        await self.assert_refused()

    async def test_only_get_is_offered(self):
        await self.sign_in()
        response = await self.post(PATH, {})
        self.assertEqual(response.status, 405)


class TestReport(DiagnosticCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.sign_in()

    async def test_no_address_or_header_value_is_ever_shown(self):
        page = await self.look(
            f"{VISITOR}, {EDGE}, 10.20.30.40:8080", "sneaky<value>, 198.51.100.77",
            **{"CF-Connecting-IP": VISITOR, "X-Real-IP": "10.20.30.41",
               "Forwarded": f'for="{VISITOR}:99";proto=https'})
        for secret in (VISITOR, EDGE, "10.20.30", "198.51.100.77", "sneaky", "8080",
                       "proto=https"):
            self.assertNotIn(secret, page)

    async def test_multiple_lines_internal_entries_ports_and_malformed(self):
        page = await self.look(f"{VISITOR}, {EDGE}:443, 10.0.0.9", "garbage, 192.168.1.1")
        self.assertIn("2 X-Forwarded-For line(s), 5 entr(ies)", page)
        rows = [(r[0], r[1], r[2], r[3], r[5]) for r in cells(page, "X-Forwarded-For entries")]
        self.assertEqual(rows, [
            ("1", "1", "private or internal", "none", "yes"),      # what 1 hop selects
            ("1", "2", "Cloudflare", "present", "no"),
            ("1", "3", "public", "none", "no"),
            ("2", "1", "private or internal", "none", "no"),
            ("2", "2", "malformed", "none", "no")])
        self.assertEqual(fact(page, "Selected"), "entry 1 from the right of header line 1")
        self.assertEqual(fact(page, "Selected type"), "private or internal")
        self.assertEqual(fact(page, "Country found"), "unknown")

    async def test_other_headers_are_reported_but_never_trusted(self):
        page = await self.look("10.0.0.9", **{"CF-Connecting-IP": "203.0.113.7",
                                              "X-Real-IP": "203.0.113.7"})
        rows = {r[0]: r for r in cells(page, "Other forwarding headers")}
        self.assertEqual(rows["CF-Connecting-IP"][1:3], ["yes", "private or internal"])
        self.assertEqual(rows["CF-Connecting-IP"][4], "IN")
        self.assertEqual(rows["Forwarded"][1], "no")
        # Present, carrying an Indian address, and still not used for eligibility.
        self.assertEqual(fact(page, "Country found"), "unknown")
        privacy = await self.client.get("/privacy", headers={
            "Host": HOST, "X-Forwarded-For": "10.0.0.9", "CF-Connecting-IP": "203.0.113.7"})
        self.assertIn("could not be estimated", await privacy.text())

    async def test_same_address_positions_are_matched_without_showing_it(self):
        page = await self.look(f"{VISITOR}, {EDGE}", **{"CF-Connecting-IP": VISITOR})
        rows = {r[0]: r for r in cells(page, "Other forwarding headers")}
        self.assertEqual(rows["CF-Connecting-IP"][5], "line 1, entry 2")

    async def test_a_forged_value_left_of_the_real_one_is_not_selected(self):
        page = await self.look(f"{diagnostic.MARKER}, 203.0.113.7", query="?forged=1",
                               **{"X-Real-IP": diagnostic.MARKER,
                                  "Forwarded": f"for={diagnostic.MARKER}"})
        self.assertIn("The test value arrived at line 1, entry 2. It is not the selected entry.", page)
        self.assertIn("still arrived in X-Real-IP and Forwarded", page)
        self.assertNotIn("Unsafe", page)
        self.assertEqual(fact(page, "Country found"), "IN")
        self.assertNotIn(diagnostic.MARKER, page)

    async def test_a_selected_forged_value_is_flagged_unsafe(self):
        page = await self.look(diagnostic.MARKER, "203.0.113.7", query="?forged=1")
        self.assertIn("<strong>Unsafe:</strong>", page)      # only line 1 is read

    async def test_a_removed_forged_value_is_reported(self):
        page = await self.look("203.0.113.7", query="?forged=1")
        self.assertIn("did not arrive in X-Forwarded-For", page)

    async def test_hostile_amounts_are_bounded(self):
        page = await self.look(", ".join(["10.0.0.1"] * 200))
        self.assertIn("200 entr(ies) (list shortened)", page)
        self.assertEqual(len(cells(page, "X-Forwarded-For entries")), diagnostic.MAX_ENTRIES)

    async def test_table_checks_pass_and_fail_honestly(self):
        page = await self.look(VISITOR)
        self.assertEqual({r[3] for r in cells(page, "Country table check")}, {"fail"})
        self.app[diagnostic.GEO_KEY] = table_with_public_ranges()
        page = await self.look(VISITOR)
        self.assertEqual({r[3] for r in cells(page, "Country table check")}, {"pass"})

    async def test_boundary_conditions_are_shown_without_addresses(self):
        page = await self.look("104.26.14.122", **{"CF-Connecting-IP": "93.184.216.34"})
        self.assertEqual([r[1] for r in cells(page, "Cloudflare boundary check")],
                         ["holds"] * 4)
        self.assertEqual(fact(page, "Cloudflare check mode"), "off")
        self.assertIn("(not used while the mode is off)", page)
        self.assertEqual(fact(page, "Country found"), "unknown")
        for secret in ("104.26.14.122", "93.184.216.34"):
            self.assertNotIn(secret, page)

    async def test_the_worker_zone_is_classified_but_never_shown(self):
        parent = HOST.split(".", 1)[1]
        for value, expected in (
                (parent, "present, naming this site&#39;s own parent domain"),
                ("edge.snapdeploy.dev", "present, naming snapdeploy.dev"),
                ("secret-zone.example", "present, naming another domain"),
                (diagnostic.WORKER_MARKER, "present, naming test value")):
            with self.subTest(value):
                page = await self.look("104.26.14.122", **{"CF-Worker": value})
                self.assertIn(expected, page)
                if value != parent:                    # the parent is in the host name
                    self.assertNotIn(value, page)
        self.assertIn("CF-Worker header: <strong>absent</strong>", await self.look(VISITOR))

    async def test_a_forged_value_in_cf_connecting_ip_is_unsafe(self):
        # A Worker that copied a visitor's X-Real-IP into CF-Connecting-IP.
        page = await self.look("104.26.14.122", query="?forged=1",
                               **{"CF-Connecting-IP": diagnostic.MARKER})
        self.assertIn("came back as CF-Connecting-IP", page)
        page = await self.look("104.26.14.122", query="?forged=1",
                               **{"CF-Connecting-IP": "93.184.216.34"})
        self.assertNotIn("came back as CF-Connecting-IP", page)

    def test_the_page_script_sends_the_markers_the_server_looks_for(self):
        script = (Path(diagnostic.__file__).parent / "static/js/network.js").read_text()
        self.assertIn(diagnostic.MARKER, script)
        self.assertIn(f'"CF-Worker": "{diagnostic.WORKER_MARKER}"', script)

    async def test_it_changes_nothing(self):
        before = (sorted((p.name, p.stat().st_mtime_ns) for p in self.root.glob("*")),
                  self.fake.calls)
        self.client.session.cookie_jar.update_cookies({"bizlens_workspace": "nonsense"})
        response = await self.client.get(PATH, headers=self.via_proxy())
        self.assertEqual(response.status, 200)
        self.assertNotIn("bizlens_workspace", response.cookies)
        self.assertFalse(self.app[PERSIST_KEY].pending())
        self.assertEqual((sorted((p.name, p.stat().st_mtime_ns) for p in self.root.glob("*")),
                          self.fake.calls), before)
        self.assertEqual(self.provider.calls, [])


def table_with_public_ranges():
    import tempfile
    from pathlib import Path
    rows = [*ROWS, ("1.1.1.0", "1.1.1.255", "AU"), ("8.8.4.0", "8.8.4.255", "US"),
            ("8.8.8.0", "8.8.8.255", "US"),
            ("2001:4860:4860::", "2001:4860:4860::ffff", "US")]
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "public.bin"
        geoip.write_table(geoip.build_ranges(rows), out, "fixture")
        return geoip.CountryTable.load(out)


class TestWithoutTrustedHops(DiagnosticCase):
    hops = 0

    async def test_reports_the_connecting_address(self):
        await self.sign_in()
        page = await self.look("203.0.113.7")
        self.assertEqual(fact(page, "Hops in effect"), "0")
        self.assertEqual(fact(page, "Selected"),
                         "the connecting address, because no proxy is trusted")


class TestLocalMode(unittest.IsolatedAsyncioTestCase):

    async def test_local_mode_has_no_diagnostic(self):
        import tempfile
        from pathlib import Path
        from aiohttp.test_utils import TestClient, TestServer
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(str(Path(folder) / "local.db"))
            async with TestClient(TestServer(app)) as client:
                self.assertEqual((await client.get(PATH)).status, 404)


if __name__ == "__main__":
    unittest.main()
