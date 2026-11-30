import socket
import unittest

from aiohttp.abc import AbstractResolver

from bizlens.robots import RobotsRules
from bizlens.safety import (
    FetchError,
    SafeResolver,
    SafetyPolicy,
    is_public_address,
    validate_url,
)


class FakeResolver(AbstractResolver):
    def __init__(self, table):
        self.table = table

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {"hostname": host, "host": address, "port": port,
             "family": socket.AF_INET, "proto": 0, "flags": 0}
            for address in self.table[host]
        ]

    async def close(self):
        pass


class TestAddresses(unittest.TestCase):

    def test_private_and_special_addresses_are_blocked(self):
        for address in (
            "127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "0.0.0.0",
            "169.254.169.254", "100.64.0.1", "224.0.0.1", "255.255.255.255",
            "::1", "::", "fe80::1", "fc00::1", "fec0::1", "::ffff:127.0.0.1",
            "::127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "not-an-ip",
        ):
            with self.subTest(address=address):
                self.assertFalse(is_public_address(address))

    def test_public_addresses_are_allowed(self):
        for address in ("8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"):
            with self.subTest(address=address):
                self.assertTrue(is_public_address(address))


class TestValidateUrl(unittest.TestCase):

    def assert_rejected(self, url):
        with self.assertRaises(FetchError, msg=url):
            validate_url(url, SafetyPolicy())

    def test_unsafe_urls_are_rejected(self):
        for url in (
            "file:///etc/passwd", "ftp://example.com", "javascript:alert(1)",
            "http://", "https://user:pw@example.com", "https://example.com:22",
            "http://example.com:8000", "http://localhost", "http://intranet",
            "http://printer.local", "http://db.internal", "http://a.localhost.",
            "http://127.0.0.1", "http://127.1", "http://2130706433",
            "http://0x7f.0.0.1", "http://0x7f000001", "http://0177.0.0.1",
            "http://[::1]", "http://[::ffff:10.0.0.1]", "http://169.254.169.254/meta",
            "http://127.0.0.1.", "http://１２７.0.0.1",
            "http://example.com\\@127.0.0.1", "http://exa mple.com",
            "http://example.com:99999",
        ):
            with self.subTest(url=url):
                self.assert_rejected(url)

    def test_normal_urls_are_accepted(self):
        for url in ("https://example.com", "http://www.example.co.in/about?x=1",
                    "https://8.8.8.8/"):
            with self.subTest(url=url):
                validate_url(url, SafetyPolicy())

    def test_test_exception_is_exact(self):
        policy = SafetyPolicy(test_exceptions=frozenset({("127.0.0.1", 5000)}))
        validate_url("http://127.0.0.1:5000/", policy)
        for url in ("http://127.0.0.1:5001/", "http://127.0.0.2:5000/"):
            with self.subTest(url=url), self.assertRaises(FetchError):
                validate_url(url, policy)


class TestSafeResolver(unittest.IsolatedAsyncioTestCase):

    async def test_name_pointing_to_private_address_is_blocked(self):
        resolver = SafeResolver(SafetyPolicy(), FakeResolver({
            "evil.com": ["10.0.0.5"],
            "mixed.com": ["8.8.8.8", "127.0.0.1"],
            "good.com": ["8.8.8.8"],
        }))
        for host in ("evil.com", "mixed.com"):
            with self.subTest(host=host), self.assertRaises(FetchError):
                await resolver.resolve(host, 443)
        self.assertEqual((await resolver.resolve("good.com", 443))[0]["host"], "8.8.8.8")


class TestRobots(unittest.TestCase):

    def test_longest_rule_wins_and_allow_breaks_ties(self):
        rules = RobotsRules.parse(
            "User-agent: *\nDisallow: /private\nAllow: /private/press\n"
            "Disallow: /tie\nAllow: /tie\n", "BizLensBot")
        self.assertFalse(rules.allowed("/private/data"))
        self.assertTrue(rules.allowed("/private/press/1"))
        self.assertTrue(rules.allowed("/tie"))
        self.assertTrue(rules.allowed("/about"))

    def test_wildcards_and_end_anchor(self):
        rules = RobotsRules.parse(
            "User-agent: *\nDisallow: /*?sort=\nDisallow: /*.pdf$\n"
            "Disallow: /a/*/secret\n", "BizLensBot")
        self.assertFalse(rules.allowed("/shop?sort=price"))
        self.assertFalse(rules.allowed("/files/report.pdf"))
        self.assertTrue(rules.allowed("/files/report.pdf.html"))
        self.assertFalse(rules.allowed("/a/b/c/secret"))
        self.assertTrue(rules.allowed("/a/secret-free"))

    def test_specific_group_replaces_wildcard_group(self):
        text = ("User-agent: *\nDisallow: /\n\nUser-agent: OtherBot\n"
                "User-agent: BizLensBot\nDisallow: /only-this\nCrawl-delay: 99\n")
        rules = RobotsRules.parse(text, "BizLensBot")
        self.assertTrue(rules.allowed("/about"))
        self.assertFalse(rules.allowed("/only-this"))
        self.assertEqual(rules.crawl_delay, 30.0)

    def test_empty_disallow_allows_everything(self):
        rules = RobotsRules.parse("User-agent: *\nDisallow:\n", "BizLensBot")
        self.assertTrue(rules.allowed("/anything"))

    def test_hostile_pattern_finishes_quickly(self):
        rules = RobotsRules.parse("User-agent: *\nDisallow: " + "*a" * 200 + "*b\n", "x")
        self.assertTrue(rules.allowed("/" + "a" * 5000))


if __name__ == "__main__":
    unittest.main()
