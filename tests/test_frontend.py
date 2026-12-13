"""The real front-end proxy (Node) against the real backend, on this computer.

Skipped when Node is not installed. Vercel itself is not involved: the headers
Vercel would set are supplied by the test."""

import asyncio
import json
import os
import re
import shutil
import unittest
from pathlib import Path
from urllib.parse import urlencode

from bizlens.web.app import PERSIST_KEY
from bizlens.web.public import OWNER_COOKIE, PublicConfig
from bizlens.web.quota import Limits
from bizlens.web.security import CSRF_KEY
from tests.test_public_turso import CODE, HOST, PROXY, SECRET, PublicCase

NODE = shutil.which("node")
HARNESS = str(Path(__file__).with_name("frontend_harness.mjs"))


@unittest.skipUnless(NODE, "Node is not installed")
class TestFrontEnd(PublicCase):

    async def start(self, **options):
        options["public"] = PublicConfig(
            HOST, CODE, SECRET.encode(), Limits(**self.limits), PROXY,
            frozenset({"127.0.0.1"}))
        await super().start(**options)

    async def forward(self, path, method="GET", *, country="IN", headers=(), body=None,
                      secret=PROXY, cookie="", **env):
        sent = [("x-forwarded-for", "203.0.113.7"), *headers]
        if country is not None:
            sent.append(("x-vercel-ip-country", country))
        if cookie:
            sent.append(("cookie", cookie))
        if body is not None:
            sent.append(("content-type", "application/x-www-form-urlencoded"))
        environment = {
            "PATH": os.environ.get("PATH", ""), "BIZLENS_PROXY_SECRET": secret,
            "BIZLENS_BACKEND_ORIGIN": f"http://127.0.0.1:{self.client.port}", **env}
        process = await asyncio.create_subprocess_exec(
            NODE, HARNESS, env=environment, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, errors = await asyncio.wait_for(process.communicate(json.dumps(
            {"url": f"https://{HOST}{path}", "method": method, "headers": sent,
             "body": body}).encode()), 30)
        self.assertEqual(process.returncode, 0, errors.decode())
        return json.loads(out)

    async def test_pages_cookies_and_a_form_go_through(self):
        page = await self.forward("/research")
        self.assertEqual(page["status"], 200, page["body"][:200])
        cookie = page["cookies"][0].split(";")[0]
        self.assertIn("bizlens_workspace=", cookie)
        form = urlencode({"csrf": self.app[CSRF_KEY], "url": self.url("a.test")})
        reply = await self.forward("/collect", "POST", body=form, cookie=cookie,
                                   headers=[("origin", f"https://{HOST}")])
        self.assertEqual(reply["status"], 303, reply["body"][:300])
        self.assertRegex(reply["headers"]["location"], r"^/jobs/\d+$")
        await asyncio.sleep(0.3)
        await self.app[PERSIST_KEY].flush()
        query = await self.forward("/compare?a=a.test&b=%20x&c=%E2%9C%93", cookie=cookie)
        self.assertEqual(query["status"], 200, query["body"][:200])   # same bytes signed

    async def test_owner_sign_in_and_diagnostic_through_the_proxy(self):
        form = urlencode({"csrf": self.app[CSRF_KEY], "code": CODE})
        reply = await self.forward("/owner", "POST", body=form)
        self.assertEqual(reply["status"], 303, reply["body"][:300])
        cookie = next(c for c in reply["cookies"] if c.startswith(OWNER_COOKIE)).split(";")[0]
        page = (await self.forward("/owner/network?forged=1", cookie=cookie, headers=[
            ("x-bizlens-country", "US"), ("x-bizlens-visitor", "0" * 32),
            ("x-bizlens-signature", "forged"), ("cf-connecting-ip", "198.51.100.1"),
            ("forwarded", "for=192.0.2.123"), ("x-real-ip", "192.0.2.123")]))["body"]
        self.assertIn("Signed front-end request</dt><dd>yes", page)
        self.assertIn("Country found</dt><dd>IN", page)
        for name in ("CF-Connecting-IP", "X-Real-IP", "Forwarded"):
            self.assertRegex(page, rf'<th scope="row">{name}</th><td>no</td>')
        self.assertNotIn("203.0.113.7", page)                   # no visitor address
        self.assertNotIn("Unsafe", page)
        unsafe = await self.forward("/owner/network?forged=1", country="AQ", cookie=cookie)
        self.assertIn("the forged country reached the app", unsafe["body"])

    async def test_ineligible_and_unknown_countries_get_no_ai(self):
        for country in ("DE", "GB", "CH", "XX", "T1", "in", None):
            with self.subTest(country=country):
                page = await self.forward("/privacy", country=country)
                self.assertRegex(page["body"], "not offered")
        self.assertIn("AI analysis is offered",
                      (await self.forward("/privacy", country="IN"))["body"])

    async def test_wrong_secret_or_setup_reaches_nothing(self):
        reply = await self.forward("/research", secret="y" * 40)
        self.assertEqual(reply["status"], 403)
        for extra in ({"secret": "short"}, {"BIZLENS_BACKEND_ORIGIN": "http://evil.example"},
                      {"VERCEL": "1"}):                     # plain http on Vercel
            with self.subTest(extra=extra):
                self.assertEqual((await self.forward("/research", **extra))["status"], 503)

    async def test_requests_are_validated(self):
        self.assertEqual((await self.forward("/research", "PUT"))["status"], 405)
        self.assertEqual((await self.forward("/collect", "DELETE"))["status"], 405)
        too_big = "url=" + "a" * (64 * 1024)
        self.assertEqual((await self.forward("/collect", "POST", body=too_big))["status"], 413)
        other = await self.forward_type("/collect", "multipart/form-data; boundary=x")
        self.assertEqual(other, 415)

    async def forward_type(self, path, content_type) -> int:
        process = await asyncio.create_subprocess_exec(
            NODE, HARNESS, env={"PATH": os.environ.get("PATH", ""),
                                "BIZLENS_PROXY_SECRET": PROXY,
                                "BIZLENS_BACKEND_ORIGIN": f"http://127.0.0.1:{self.client.port}"},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        out, _ = await process.communicate(json.dumps(
            {"url": f"https://{HOST}{path}", "method": "POST",
             "headers": [["content-type", content_type]], "body": "x"}).encode())
        return json.loads(out)["status"]


class TestFrontEndFiles(unittest.TestCase):

    def test_no_secret_or_package_reaches_the_browser(self):
        root = Path(__file__).resolve().parent.parent
        package = json.loads((root / "frontend/package.json").read_text())
        self.assertNotIn("dependencies", package)
        self.assertNotIn("devDependencies", package)
        for path in (root / "bizlens/web/static").rglob("*"):
            if path.suffix in (".js", ".html"):
                self.assertNotRegex(path.read_text(), "BIZLENS_PROXY_SECRET|x-bizlens")
        build = (root / "frontend/build.mjs").read_text()
        self.assertEqual(len(re.findall(r"cpSync\(source|cpSync\(join\(source", build)), 2)
