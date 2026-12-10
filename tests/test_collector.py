"""End-to-end collector tests against local test sites (no internet needed)."""

import asyncio
import socket
import sqlite3
import unittest

from aiohttp import web
from aiohttp.abc import AbstractResolver
from aiohttp.test_utils import TestServer

from bizlens import db
from bizlens.collector import collect
from bizlens.extract import classify_page, extract_content, page_key, skip_reason
from bizlens.safety import SafetyPolicy

FILLER = "This sentence gives the page enough readable text to look real. " * 5


def html(title, body="", links=()):
    anchors = "".join(f'<a href="{link}">link</a> ' for link in links)
    return (f"<html><head><title>{title}</title></head><body><main><h1>{title}</h1>"
            f"<p>{title}. {FILLER}</p>{body}{anchors}</main></body></html>")


class LocalResolver(AbstractResolver):
    """Point every test host name at loopback."""

    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [{"hostname": host, "host": "127.0.0.1", "port": port,
                 "family": socket.AF_INET, "proto": 0, "flags": 0}]

    async def close(self):
        pass


class Site:
    def __init__(self):
        self.hits: list[str] = []
        self.agents: set[str] = set()
        self.routes: dict[str, object] = {}
        app = web.Application()
        app.router.add_get("/{tail:.*}", self.handle)
        self.server = TestServer(app, host="127.0.0.1")

    async def handle(self, request):
        self.hits.append(f"{request.url.host}{request.path_qs}")
        self.agents.add(request.headers.get("User-Agent", ""))
        route = self.routes.get(f"{request.url.host}{request.path}") \
            or self.routes.get(request.path)
        if route is None:
            return web.Response(status=404, text="missing")
        if isinstance(route, str):
            return web.Response(text=route, content_type="text/html")
        return await route(request)


def redirect(location):
    async def handler(request):
        return web.Response(status=302, headers={"Location": location})
    return handler


def reply(**kwargs):
    async def handler(request):
        return web.Response(**kwargs)
    return handler


class CollectorTestCase(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.site = Site()
        self.forbidden = Site()    # stands in for an internal service
        self.forbidden.routes["/secret"] = html("Secret")
        await self.site.server.start_server()
        await self.forbidden.server.start_server()
        self.port = self.site.server.port
        self.base = f"http://shop.test:{self.port}"
        # Only the public test site is excepted; the second server stays private.
        self.policy = SafetyPolicy(
            test_exceptions=frozenset({("127.0.0.1", self.port)}),
            allowed_ports=frozenset({80, 443, self.forbidden.server.port}),
        )

    async def asyncTearDown(self):
        await self.site.server.close()
        await self.forbidden.server.close()

    async def run_collect(self, url=None, **options):
        options.setdefault("delay", 0)
        options.setdefault("policy", self.policy)
        options.setdefault("resolver", LocalResolver())
        return await collect(url or f"{self.base}/", **options)

    def paths(self, result):
        return {page.url.removeprefix(self.base) for page in result.pages}

    def reasons(self, result):
        return {failure.reason for failure in result.failures}


class TestCrawling(CollectorTestCase):

    async def test_important_pages_come_first(self):
        self.site.routes.update({
            "/": html("Home", links=["/blog", "/careers", "/privacy", "/investors",
                                     "/products", "/about"]),
            **{p: html(p) for p in ("/blog", "/careers", "/privacy", "/investors",
                                    "/products", "/about")},
        })
        result = await self.run_collect(max_pages=4, max_concurrency=1)
        self.assertEqual(self.paths(result), {"/", "/about", "/products", "/investors"})
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.domain, "shop.test")
        self.assertEqual(self.site.agents, {"BizLensBot/0.1"})

    async def test_failed_pages_do_not_use_the_page_limit(self):
        self.site.routes.update({
            "/": html("Home", links=["/about", "/products", "/pricing", "/press"]),
            "/pricing": html("Pricing"), "/press": html("Press"),
        })
        result = await self.run_collect(max_pages=3, max_concurrency=3)
        self.assertEqual(len(result.pages), 3)
        self.assertEqual(len(result.failures), 2)

    async def test_page_limit_is_never_exceeded(self):
        links = [f"/p{i}" for i in range(20)]
        self.site.routes.update({"/": html("Home", links=links),
                                 **{p: html(p) for p in links}})
        result = await self.run_collect(max_pages=5, max_concurrency=5)
        self.assertEqual(len(result.pages), 5)
        self.assertEqual(len([h for h in self.site.hits
                              if "robots" not in h and "sitemap" not in h]), 5)

    async def test_skips_account_files_offsite_and_duplicates(self):
        same = html("Same")
        self.site.routes.update({
            "/": html("Home", links=[
                "/login", "/cart", "/brochure.pdf", "https://other.com/x",
                "mailto:a@shop.test", "http://[bad", "/a", "/a#part",
                "/a?utm_source=x", "/copy"]),
            "/a": same, "/copy": same,
        })
        result = await self.run_collect()
        self.assertEqual(len(result.pages), 2)
        self.assertEqual(result.skipped["account_or_cart_page"], 2)
        self.assertEqual(result.skipped["not_a_web_page"], 1)
        self.assertEqual(result.skipped["duplicate_page"], 1)
        requested = {hit.removeprefix("shop.test") for hit in self.site.hits} - {"/sitemap.xml"}
        self.assertEqual(requested, {"/robots.txt", "/", "/a", "/copy"})

    async def test_meaningful_query_strings_are_separate_pages(self):
        self.site.routes["/"] = html("Home", links=["/item?id=1", "/item?id=2"])

        async def item(request):
            return web.Response(text=html(f"Item {request.query['id']}"),
                                content_type="text/html")
        self.site.routes["/item"] = item
        result = await self.run_collect()
        self.assertEqual(len(result.pages), 3)

    async def test_query_variants_wait_for_plain_pages(self):
        links = ["/?page=2", "/pricing?page=2", "/pricing?page=3", "/blog", "/careers"]
        self.site.routes.update({"/": html("Home", links=links),
                                 "/blog": html("Blog"), "/careers": html("Careers")})
        result = await self.run_collect(max_pages=3, max_concurrency=1)
        self.assertEqual(self.paths(result), {"/", "/blog", "/careers"})

    async def test_start_redirect_to_www_keeps_following_links(self):
        www = f"http://www.shop.test:{self.port}"
        self.site.routes.update({
            "shop.test/": redirect(f"{www}/"),
            "www.shop.test/": html("Home", links=["/about", f"{self.base}/pricing"]),
            "/about": html("About"), "/pricing": html("Pricing"),
        })
        result = await self.run_collect()
        self.assertEqual(len(result.pages), 3)
        self.assertEqual(result.resolved_url, f"{www}/")
        self.assertEqual(result.warnings, [])

    async def test_start_redirect_to_other_host_warns(self):
        self.site.routes.update({
            "shop.test/": redirect(f"http://brand.test:{self.port}/"),
            "brand.test/": html("Brand"),
        })
        result = await self.run_collect()
        self.assertEqual(result.domain, "brand.test")
        self.assertIn("redirected", result.warnings[0])

    async def test_later_offsite_redirect_is_not_requested(self):
        self.site.routes.update({
            "/": html("Home", links=["/out"]),
            "/out": redirect(f"http://other.test:{self.port}/landing"),
        })
        result = await self.run_collect()
        self.assertIn("off_site_redirect", self.reasons(result))
        self.assertNotIn("other.test/landing", self.site.hits)

    async def test_extra_urls_are_labelled_user_provided(self):
        self.site.routes.update({
            "shop.test/": html("Home"),
            "ir.shop.test/reports": html("Investor reports", links=["/more"]),
            "ir.shop.test/more": html("More"),
        })
        result = await self.run_collect(
            extra_urls=[f"http://ir.shop.test:{self.port}/reports"])
        kinds = {page.url.split("//")[1].split(":")[0]: page.source_type
                 for page in result.pages}
        self.assertEqual(kinds, {"shop.test": "company_website",
                                 "ir.shop.test": "user_provided"})
        self.assertEqual(len(result.pages), 3)

    async def test_redirect_loop_stops(self):
        self.site.routes["/"] = redirect("/")
        result = await self.run_collect()
        self.assertEqual(result.status, "failed")
        self.assertIn("too_many_redirects", self.reasons(result))

    async def test_oversized_and_non_html_pages_are_rejected(self):
        self.site.routes.update({
            "/": html("Home", links=["/big", "/data"]),
            "/big": html("Big", body="x" * 20_000),
            "/data": reply(text="{}", content_type="application/json"),
        })
        result = await self.run_collect(max_bytes=5_000)
        self.assertEqual(self.reasons(result), {"too_large", "not_html"})
        self.assertEqual(len(result.pages), 1)

    async def test_slow_page_times_out(self):
        async def slow(request):
            await asyncio.sleep(2)
            return web.Response(text=html("Slow"), content_type="text/html")
        self.site.routes.update({"/": html("Home", links=["/slow"]), "/slow": slow})
        result = await self.run_collect(timeout=0.3)
        self.assertIn("timeout", self.reasons(result))

    async def test_overall_time_limit_gives_partial_result(self):
        async def slow(request):
            await asyncio.sleep(3)
            return web.Response(text=html("Slow"), content_type="text/html")
        self.site.routes.update({"/": html("Home", links=["/slow"]), "/slow": slow})
        result = await self.run_collect(max_seconds=0.5)
        self.assertEqual(result.status, "partial")
        self.assertEqual(len(result.pages), 1)

    async def test_repeated_429_stops_the_crawl(self):
        links = [f"/p{i}" for i in range(10)]
        self.site.routes.update({"/": html("Home", links=links),
                                 **{p: reply(status=429) for p in links}})
        result = await self.run_collect(max_concurrency=1)
        self.assertEqual(len(result.failures), 3)
        self.assertEqual(result.status, "partial")

    async def test_thin_pages_warn_about_javascript(self):
        self.site.routes["/"] = '<html><body><div id="root"></div></body></html>'
        result = await self.run_collect()
        self.assertTrue(any("JavaScript" in w for w in result.warnings))

    async def test_request_delay_is_applied(self):
        self.site.routes.update({"/": html("Home", links=["/a", "/b"]),
                                 "/a": html("A"), "/b": html("B")})
        started = asyncio.get_running_loop().time()
        await self.run_collect(delay=0.15)
        # robots.txt plus three pages: at least three gaps.
        self.assertGreaterEqual(asyncio.get_running_loop().time() - started, 0.44)


class TestRobotsHandling(CollectorTestCase):

    async def test_disallowed_pages_are_never_requested(self):
        self.site.routes.update({
            "/robots.txt": reply(text="User-agent: *\nDisallow: /private"),
            "/": html("Home", links=["/private/a", "/open", "/jump"]),
            "/open": html("Open"), "/jump": redirect("/private/b"),
        })
        result = await self.run_collect()
        self.assertFalse([h for h in self.site.hits if "/private" in h])
        self.assertIn("blocked_by_robots", self.reasons(result))
        self.assertEqual(len([h for h in self.site.hits if h.endswith("robots.txt")]), 1)

    async def test_robots_server_error_means_do_not_crawl(self):
        self.site.routes.update({"/robots.txt": reply(status=500), "/": html("Home")})
        result = await self.run_collect()
        self.assertEqual(result.pages, [])
        self.assertIn("robots_unavailable", self.reasons(result))
        self.assertEqual(self.site.hits, ["shop.test/robots.txt"])

    async def test_robots_forbidden_means_do_not_crawl(self):
        self.site.routes.update({"/robots.txt": reply(status=403), "/": html("Home")})
        result = await self.run_collect()
        self.assertIn("blocked_by_robots", self.reasons(result))
        self.assertEqual(self.site.hits, ["shop.test/robots.txt"])


class TestBlockedAddresses(CollectorTestCase):

    def secret(self, host="127.0.0.1"):
        return f"http://{host}:{self.forbidden.server.port}/secret"

    async def assert_blocked(self, result):
        self.assertIn("blocked_address", self.reasons(result))
        self.assertEqual(self.forbidden.hits, [], "internal server was contacted")

    async def test_private_start_url(self):
        await self.assert_blocked(await self.run_collect(self.secret()))

    async def test_start_url_redirecting_to_private_ip(self):
        self.site.routes["/"] = redirect(self.secret())
        await self.assert_blocked(await self.run_collect())

    async def test_redirect_to_shorthand_loopback(self):
        # aiohttp would connect to these without asking the resolver.
        for host in ("127.1", "2130706433"):
            with self.subTest(host=host):
                self.site.routes["/"] = redirect(self.secret(host))
                await self.assert_blocked(await self.run_collect())

    async def test_name_resolving_to_private_address(self):
        await self.assert_blocked(await self.run_collect(self.secret("internal.test")))

    async def test_robots_redirect_to_private_address(self):
        self.site.routes.update({"/robots.txt": redirect(self.secret()),
                                 "/": html("Home")})
        await self.assert_blocked(await self.run_collect())

    async def test_default_policy_blocks_loopback_names(self):
        result = await self.run_collect("http://shop.test/", policy=SafetyPolicy())
        self.assertEqual(result.status, "failed")
        self.assertIn("blocked_address", self.reasons(result))


class TestStorage(CollectorTestCase):

    async def test_crawl_is_saved_with_sources_and_failures(self):
        self.site.routes.update({"/": html("Home", links=["/about", "/gone"]),
                                 "/about": html("About")})
        result = await self.run_collect()
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        run_id = db.save_crawl(connection, result)
        db.save_crawl(connection, result)   # saving again must not duplicate sources

        rows = connection.execute(
            "SELECT p.page_type, p.text, s.url, s.source_type, s.accessed_at "
            "FROM pages p JOIN sources s ON s.id = p.source_id "
            "WHERE p.crawl_run_id = ? ORDER BY p.id", (run_id,)).fetchall()
        self.assertEqual([r["page_type"] for r in rows], ["home", "about"])
        self.assertIn("About.", rows[1]["text"])
        self.assertTrue(all(r["accessed_at"] for r in rows))
        count = lambda table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        self.assertEqual((count("companies"), count("sources"), count("fetch_failures")),
                         (1, 2, 2))
        self.assertIsNone(connection.execute("SELECT name FROM companies").fetchone()[0])

    async def test_empty_crawl_is_not_saved(self):
        result = await self.run_collect()
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        with self.assertRaises(ValueError):
            db.save_crawl(connection, result)

    def test_schema_rejects_unknown_claim_label_and_empty_evidence(self):
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        connection.execute("PRAGMA foreign_keys = OFF")
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO claims (crawl_run_id, section, statement, label) "
                               "VALUES (1, 's', 'x', 'verified_fact')")
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO claim_evidence (claim_id, source_id, excerpt) "
                               "VALUES (1, 1, '   ')")


class TestExtraction(unittest.TestCase):

    def test_text_keeps_sentences_whole_and_drops_hidden_code(self):
        content = extract_content(
            "<html><head><title>T</title><meta name='Description' content='D'>"
            "<script type='application/ld+json'>{\"name\": \"Acme\"}</script></head>"
            "<body><p>We deli<b>ver</b>\n food.</p><div hidden>secret</div>"
            "<script>var x</script><!-- note --><ul><li>One</li><li>Two</li></ul></body></html>")
        self.assertEqual(content["text"], "We deliver food.\nOne\nTwo")
        self.assertEqual((content["title"], content["meta_description"]), ("T", "D"))
        self.assertEqual(content["json_ld"], [{"name": "Acme"}])

    def test_page_types_and_skips_match_whole_segments(self):
        self.assertEqual(classify_page("https://x.com/en/about-us.html")[0], "about")
        self.assertEqual(classify_page("https://x.com/legal/terms")[0], "legal")
        self.assertEqual(classify_page("https://x.com/")[0], "home")
        self.assertEqual(classify_page("https://x.com/?page=2")[0], "other")
        self.assertEqual(classify_page("https://x.com/for-business")[0], "partners")
        self.assertIsNone(skip_reason("https://x.com/accounting-software"))
        self.assertEqual(skip_reason("https://x.com/u/someone"), "personal_profile")
        self.assertEqual(skip_reason("https://x.com/account/orders"), "account_or_cart_page")

    def test_page_key_ignores_tracking_and_order(self):
        self.assertEqual(page_key("https://X.com/a/?b=2&a=1&utm_id=9#top"),
                         page_key("http://x.com/a?a=1&b=2"))


if __name__ == "__main__":
    unittest.main()
