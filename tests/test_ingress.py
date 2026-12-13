"""CF-Connecting-IP is believed only behind the verified boundary. No network;
the "public" addresses are invented rows in a fixture table."""

import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import make_mocked_request
from multidict import CIMultiDict

from bizlens import geoip
from bizlens.web import ingress
from bizlens.web.public import PublicConfig
from bizlens.web.quota import Limits
from tests.test_deploy import ContainerCase, ROWS
from tests.test_public_turso import CODE, HOST, SECRET

VISITOR = "93.184.216.34"                  # IN in the table below
VISITOR6 = "2400:aaaa::1234"               # JP
EDGE = "104.26.14.122"                     # Cloudflare
EDGE6 = "2606:4700::6810:1"
WORKER = "2a06:98c0:3600::103"             # what a cross-zone Worker sends
OUTSIDER = "93.184.216.99"
MORE = [("93.184.216.0", "93.184.216.255", "IN"), ("2400:aaaa::", "2400:aaaa::ffff", "JP"),
        ("104.16.0.0", "104.31.255.255", "US"), ("2606:4700::", "2606:4700:ffff::", "US")]


def table_path(folder) -> str:
    out = Path(folder) / "country.bin"
    geoip.write_table(geoip.build_ranges([*ROWS, *MORE]), out, "fixture")
    return str(out)


def request(headers, peer="10.0.0.5"):
    mocked = make_mocked_request("GET", "/", headers=CIMultiDict(headers))
    return mocked.clone(remote=peer)


GOOD = [("X-Forwarded-For", EDGE), ("CF-Connecting-IP", VISITOR)]


class TestCheck(unittest.TestCase):

    def verified(self, headers, peer="10.0.0.5") -> str:
        return ingress.check(request(headers, peer))[0]

    def test_the_observed_platform_request_passes(self):
        self.assertEqual(self.verified(GOOD), VISITOR)
        self.assertEqual(self.verified([("X-Forwarded-For", EDGE6),
                                        ("CF-Connecting-IP", VISITOR6)]), VISITOR6)

    def test_bypass_and_forgery_give_no_address(self):
        cases = {
            "direct to the platform, edge headers forged": [
                ("X-Forwarded-For", OUTSIDER), ("CF-Connecting-IP", VISITOR)],
            "platform appended instead of replacing": [
                ("X-Forwarded-For", f"{EDGE}, {OUTSIDER}"), ("CF-Connecting-IP", VISITOR)],
            "second X-Forwarded-For line": [*GOOD, ("X-Forwarded-For", EDGE)],
            "no X-Forwarded-For": [("CF-Connecting-IP", VISITOR)],
            "edge entry with a port": [("X-Forwarded-For", EDGE + ":443"),
                                       ("CF-Connecting-IP", VISITOR)],
            "no CF-Connecting-IP": [("X-Forwarded-For", EDGE)],
            "two CF-Connecting-IP": [*GOOD, ("CF-Connecting-IP", VISITOR)],
            "a list": [("X-Forwarded-For", EDGE), ("CF-Connecting-IP", f"{VISITOR}, {VISITOR}")],
            "malformed": [("X-Forwarded-For", EDGE), ("CF-Connecting-IP", "unknown")],
            "private": [("X-Forwarded-For", EDGE), ("CF-Connecting-IP", "10.1.1.1")],
            "Cloudflare as visitor": [("X-Forwarded-For", EDGE), ("CF-Connecting-IP", EDGE)],
            "cross-zone Worker": [("X-Forwarded-For", EDGE6), ("CF-Connecting-IP", WORKER)],
            "Worker header": [*GOOD, ("CF-Worker", "attacker.example")],
            # Seen live: no zone name is trusted, not even the platform's own.
            "platform-looking Worker": [*GOOD, ("CF-Worker", "snapdeploy.app")],
            "empty Worker header": [*GOOD, ("CF-Worker", "")],
            "only Forwarded and X-Real-IP": [("X-Forwarded-For", EDGE),
                                             ("X-Real-IP", VISITOR),
                                             ("Forwarded", f"for={VISITOR}")],
        }
        for name, headers in cases.items():
            with self.subTest(name):
                self.assertEqual(self.verified(headers), "")

    def test_a_public_peer_is_not_the_platform(self):
        self.assertEqual(self.verified(GOOD, peer=OUTSIDER), "")

    def test_configuration_is_explicit_and_exclusive(self):
        base = {"BIZLENS_PUBLIC_HOST": HOST, "BIZLENS_OWNER_CODE": CODE,
                "BIZLENS_SECRET_KEY": "k" * 40}
        self.assertFalse(PublicConfig.from_environment(base).cloudflare_ingress)
        self.assertTrue(PublicConfig.from_environment(
            {**base, "BIZLENS_CLOUDFLARE_INGRESS": "1"}).cloudflare_ingress)
        for bad in ({"BIZLENS_CLOUDFLARE_INGRESS": "yes"},
                    {"BIZLENS_CLOUDFLARE_INGRESS": "1", "BIZLENS_PROXY_HOPS": "1"}):
            with self.assertRaises(ValueError):
                PublicConfig.from_environment({**base, **bad})


class SiteCase(ContainerCase):
    hops = 0

    def use_table(self):
        from bizlens.web.public import GEO_KEY
        with tempfile.TemporaryDirectory() as folder:
            self.app[GEO_KEY] = geoip.CountryTable.load(table_path(folder))

def visitor_country_of(app, headers, peer="10.0.0.5") -> str:
    from bizlens.web.public import visitor_country
    mocked = make_mocked_request("GET", "/", headers=CIMultiDict(headers), app=app)
    return visitor_country(mocked.clone(remote=peer))


class TestModeOff(SiteCase):

    async def test_no_header_changes_the_country(self):
        self.use_table()
        for headers in (GOOD, [("Forwarded", f"for={VISITOR}")], [("X-Real-IP", VISITOR)],
                        [("CF-Connecting-IP", VISITOR)]):
            self.assertEqual(visitor_country_of(self.app, headers), "")


class TestModeOn(SiteCase):

    async def start(self, **options):
        options["public"] = PublicConfig(HOST, CODE, SECRET.encode(), Limits(**self.limits),
                                         cloudflare_ingress=True)
        await super().start(**options)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.use_table()

    async def test_the_live_pages_use_the_verified_address(self):
        async def privacy(*headers) -> str:
            response = await self.client.get(
                "/privacy", headers=CIMultiDict([("Host", HOST), *headers]))
            self.assertEqual(response.status, 200)
            return await response.text()

        self.assertNotIn("could not be estimated", await privacy(*GOOD))
        forged = [("X-Forwarded-For", OUTSIDER), ("CF-Connecting-IP", VISITOR)]
        self.assertIn("could not be estimated", await privacy(*forged))

    async def test_country_comes_only_from_a_verified_request(self):
        self.assertEqual(visitor_country_of(self.app, GOOD), "IN")
        self.assertEqual(visitor_country_of(self.app, [("X-Forwarded-For", OUTSIDER),
                                                       ("CF-Connecting-IP", VISITOR)]), "")
        # Failing the check never falls back to the connecting or edge address.
        self.assertEqual(visitor_country_of(self.app, GOOD, peer=OUTSIDER), "")
        self.assertEqual(visitor_country_of(self.app, [("X-Forwarded-For", EDGE)]), "")


class TestHopsNeverGeolocateAnEdge(SiteCase):
    hops = 1

    async def test_a_cloudflare_entry_is_unknown(self):
        self.use_table()
        self.assertEqual(visitor_country_of(self.app, [("X-Forwarded-For", EDGE)]), "")
        self.assertEqual(visitor_country_of(self.app, [("X-Forwarded-For", VISITOR)]), "IN")


class TestIPv6Table(unittest.TestCase):

    def test_boundaries_survive_the_build_across_64_bit_halves(self):
        rows = [("2001:4860::", "2001:4860:ffff:ffff:ffff:ffff:ffff:ffff", "US"),
                ("2001:4861::", "2001:4861::", "CA"),
                ("2400:aaaa::", "2400:aaaa:0:1::ffff", "JP"),
                ("8.8.8.0", "8.8.8.255", "US")]
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "t.bin"
            geoip.write_table(geoip.build_ranges(rows), out, "fixture")
            table = geoip.CountryTable.load(out)
        for address, country in {
                "2001:4860:4860::8888": "US", "2001:4860:ffff:ffff:ffff:ffff:ffff:ffff": "US",
                "2001:4861::": "CA", "2001:4861::1": "", "2001:485f:ffff::1": "",
                "2400:aaaa:0:1::1": "JP", "2400:aaaa:0:2::": "",
                "::ffff:8.8.8.8": "US", "8.8.8.8": "US"}.items():
            with self.subTest(address):
                self.assertEqual(table.country(address), country)


if __name__ == "__main__":
    unittest.main()
