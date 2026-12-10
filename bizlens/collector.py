"""Safe, prioritised data collection built on the original AsyncCrawler.

Run:  uv run -m bizlens.collector https://example.com
"""

import argparse
import asyncio
import hashlib
import heapq
import re
import sys
import zlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

import aiohttp
from aiohttp.abc import AbstractResolver
from yarl import URL

from bizlens import db
from bizlens.extract import (
    classify_link,
    classify_page,
    clean_url,
    extract_content,
    link_texts,
    page_data_from_html,
    page_key,
    same_content,
    sitemap_locations,
    skip_reason,
)
from bizlens.robots import RobotsRules
from bizlens.safety import FetchError, SafeResolver, SafetyPolicy, validate_url
from crawl import AsyncCrawler

AGENT = "BizLensBot"
USER_AGENT = f"{AGENT}/0.1"
HTML_TYPES = ("text/html", "application/xhtml+xml")
REDIRECTS = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 5
MAX_BYTES = 2_000_000
MAX_ROBOTS_BYTES = 500_000
MAX_PAGES_LIMIT = 100
MAX_CONCURRENCY_LIMIT = 5
MAX_QUEUE = 5_000
MAX_QUERY_VARIANTS = 2
CROWDING_STEP = 5      # each further 5 pages of one type wait a little longer
MAX_SITEMAPS = 4       # the index plus a few child sitemaps
MAX_SITEMAP_LINKS = 40
MAX_SITEMAP_PER_TYPE = 8
SITEMAP_TYPES = ("about", "pricing", "products", "solutions", "partners", "investors",
                 "press", "careers", "contact")
QUERY_PENALTY = 10   # ?page=2 and similar wait until plain pages are done
MAX_RATE_LIMITS = 3
THIN_TEXT_CHARS = 200
# A "not found" page served with HTTP 200 (a soft 404), judged from the title
# and main heading only, so ordinary text mentioning "not found" is kept.
NOT_FOUND = re.compile(
    r"^\s*404\s*$|\b(?:page|file|content|resource)\s+(?:was\s+)?not\s+found\b"
    r"|\b404\b.{0,20}\bnot\s+found\b|\berror\s*404\b|\b404\s+error\b", re.I)
ENCODINGS = {"": None, "identity": None, "gzip": 16 + zlib.MAX_WBITS,
             "x-gzip": 16 + zlib.MAX_WBITS, "deflate": zlib.MAX_WBITS}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def host_variants(host: str) -> set[str]:
    bare = host.removeprefix("www.")
    return {bare, f"www.{bare}"}


@dataclass
class Response:
    url: str
    body: str
    truncated: bool = False


@dataclass
class PageRecord:
    url: str
    key: str
    page_type: str
    depth: int
    source_type: str
    accessed_at: str
    title: str
    meta_description: str
    heading: str
    first_paragraph: str
    text: str
    text_truncated: bool
    content_hash: str
    json_ld: list
    outgoing_links: list[str]
    image_urls: list[str]


@dataclass
class Failure:
    url: str
    reason: str
    detail: str = ""
    status: int | None = None


@dataclass
class CrawlResult:
    requested_url: str
    resolved_url: str = ""
    domain: str = ""
    status: str = "failed"          # completed | partial | failed
    started_at: str = field(default_factory=utc_now)
    finished_at: str = ""
    pages: list[PageRecord] = field(default_factory=list)
    failures: list[Failure] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    warnings: list[str] = field(default_factory=list)


class SafeCrawler(AsyncCrawler):
    def __init__(
        self,
        base_url: str,
        max_concurrency: int = 3,
        max_pages: int = 20,
        *,
        extra_urls: list[str] | None = None,
        delay: float = 0.5,
        timeout: float = 20.0,
        max_seconds: float = 180.0,
        max_bytes: int = MAX_BYTES,
        policy: SafetyPolicy | None = None,
        resolver: AbstractResolver | None = None,
    ):
        if "://" not in base_url:
            base_url = f"https://{base_url}"
        super().__init__(
            base_url,
            max_concurrency=max(1, min(max_concurrency, MAX_CONCURRENCY_LIMIT)),
            max_pages=max(1, min(max_pages, MAX_PAGES_LIMIT)),
        )
        self.extra_urls = extra_urls or []
        self.delay = delay
        self.timeout = timeout
        self.max_seconds = max_seconds
        self.max_bytes = max_bytes
        self.policy = policy or SafetyPolicy()
        self.inner_resolver = resolver

        self.allowed_hosts: set[str] = set()
        self.user_hosts: set[str] = set()
        self.result = CrawlResult(requested_url=base_url)
        self._queue: list[tuple[int, int, int, str, str]] = []
        self._sequence = 0
        self._query_variants: Counter = Counter()
        self._queued_types: Counter = Counter()
        self._placeholder_pages = 0
        self._hashes: set[str] = set()
        self._robots: dict[str, asyncio.Task] = {}
        self._rate_lock = asyncio.Lock()
        self._next_request = 0.0
        self._rate_limits = 0

    async def __aenter__(self):
        resolver = SafeResolver(self.policy, self.inner_resolver)
        self.session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=resolver, limit=self.max_concurrency),
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            cookie_jar=aiohttp.DummyCookieJar(),
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"},
            auto_decompress=False,   # see _read_limited
            trust_env=False,   # a proxy would bypass the address checks
        )
        return self

    # ---- fetching -------------------------------------------------------

    async def _wait_turn(self, minimum_delay: float) -> None:
        async with self._rate_lock:
            loop = asyncio.get_running_loop()
            if self._next_request > loop.time():
                await asyncio.sleep(self._next_request - loop.time())
            self._next_request = loop.time() + max(self.delay, minimum_delay)

    async def _read_limited(self, response, limit: int) -> tuple[bytes, bool]:
        """Read at most `limit` bytes, counted after decompression. Decompression
        is done here so a small compressed reply cannot expand without bound."""
        encoding = response.headers.get("Content-Encoding", "").strip().lower()
        if encoding not in ENCODINGS:
            raise FetchError("unsupported_encoding", encoding)
        window = ENCODINGS[encoding]
        decoder = zlib.decompressobj(window) if window else None
        body = bytearray()
        received = 0
        try:
            async for chunk in response.content.iter_chunked(16_384):
                received += len(chunk)
                if decoder:
                    chunk = decoder.decompress(chunk, limit + 1 - len(body))
                body.extend(chunk)
                if len(body) > limit or received > limit:
                    return bytes(body[:limit]), True
        except zlib.error as error:
            raise FetchError("bad_encoding", str(error)) from error
        return bytes(body), False

    async def _request(
        self,
        url: str,
        *,
        scope: set[str] | None,
        robots: bool,
        html_only: bool = True,
    ) -> Response:
        """GET a URL, validating every redirect hop before it is requested.

        `robots=False` is used only to fetch robots.txt itself.
        """
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            target = validate_url(current, self.policy)
            if scope is not None and target.host not in scope:
                raise FetchError("off_site_redirect", current)
            crawl_delay = 0.0
            if robots:
                rules = await self._robots_for(target)
                if not rules.allowed(target.raw_path_qs):
                    raise FetchError("blocked_by_robots", current)
                crawl_delay = rules.crawl_delay or 0.0
            await self._wait_turn(crawl_delay)
            try:
                async with self.session.get(target, allow_redirects=False) as response:
                    if response.status in REDIRECTS:
                        location = response.headers.get("Location")
                        if not location:
                            raise FetchError("bad_redirect", current, response.status)
                        try:
                            current = str(target.join(URL(location)))
                        except ValueError as error:
                            raise FetchError("bad_redirect", location) from error
                        continue
                    if response.status >= 400:
                        raise FetchError("http_error", f"HTTP {response.status}", response.status)

                    limit = self.max_bytes if robots else MAX_ROBOTS_BYTES
                    if robots and html_only:
                        content_type = response.headers.get("Content-Type", "").lower()
                        if not content_type.startswith(HTML_TYPES):
                            raise FetchError("not_html", content_type or "no content type")
                    raw, truncated = await self._read_limited(response, limit)
                    if truncated and robots:
                        raise FetchError("too_large", f"over {limit} bytes")
                    try:
                        text = raw.decode(response.charset or "utf-8", errors="replace")
                    except LookupError:
                        text = raw.decode("utf-8", errors="replace")
                    return Response(str(target), text, truncated)
            except asyncio.TimeoutError as error:
                raise FetchError("timeout", current) from error
            except (aiohttp.ClientError, OSError) as error:
                raise FetchError("network_error", f"{type(error).__name__}: {error}") from error
        raise FetchError("too_many_redirects", url)

    async def _load_robots(self, origin: URL) -> RobotsRules:
        try:
            response = await self._request(
                str(origin.with_path("/robots.txt")), scope=None, robots=False
            )
        except FetchError as error:
            status = error.status
            if status in (401, 403):
                return RobotsRules.disallow_all()
            if status is not None and 400 <= status < 500 and status != 429:
                return RobotsRules()   # no robots.txt: nothing is disallowed
            if error.reason in ("blocked_address", "blocked_port", "invalid_url"):
                raise
            # Server or network trouble: do not assume permission.
            raise FetchError("robots_unavailable", error.detail or error.reason, status) from error
        return RobotsRules.parse(response.body, AGENT)

    async def _robots_for(self, target: URL) -> RobotsRules:
        origin = target.origin()
        key = str(origin)
        if key not in self._robots:
            self._robots[key] = asyncio.create_task(self._load_robots(origin))
        return await asyncio.shield(self._robots[key])

    async def get_html(self, url: str) -> str:
        """Same contract as the original crawler, with the safety checks."""
        scope = self.allowed_hosts or None
        return (await self._request(url, scope=scope, robots=True)).body

    # ---- queue ----------------------------------------------------------

    async def add_page_visit(self, normalized_url: str) -> bool:
        """Mark a URL as scheduled. The page limit applies to saved pages."""
        async with self.lock:
            if normalized_url in self.visited:
                return False
            self.visited.add(normalized_url)
            return True

    async def _enqueue(self, url: str, depth: int, source_type: str, seed: bool = False,
                       anchor: str = "") -> None:
        try:
            url = clean_url(url)
            parsed = validate_url(url, self.policy)
        except (FetchError, ValueError):
            self.result.skipped["unsupported_or_unsafe_link"] += 1
            return
        if parsed.host not in self.allowed_hosts:
            self.result.skipped["other_website"] += 1
            return
        reason = skip_reason(url)
        if reason and not seed:
            self.result.skipped[reason] += 1
            return
        if len(self._queue) >= MAX_QUEUE:
            self.result.skipped["queue_full"] += 1
            return
        key = page_key(url)
        if not await self.add_page_visit(key):
            return
        if parsed.query_string and not seed:
            path = key.split("?", 1)[0]
            self._query_variants[path] += 1
            if self._query_variants[path] > MAX_QUERY_VARIANTS:
                self.result.skipped["too_many_query_variants"] += 1
                return
        page_type, base = classify_link(url, anchor)
        self._queued_types[page_type] += 1
        # Many pages of one kind must not crowd out the others.
        priority = -1 if seed else base + (self._queued_types[page_type] - 1) // CROWDING_STEP
        if parsed.query_string and not seed:
            priority += QUERY_PENALTY
        if parsed.host in self.user_hosts:
            source_type = "user_provided"
        self._sequence += 1
        heapq.heappush(self._queue, (priority, depth, self._sequence, url, source_type))

    # ---- processing -----------------------------------------------------

    def _fail(self, url: str, error: FetchError) -> None:
        self.result.failures.append(Failure(url, error.reason, error.detail, error.status))
        if error.status == 429:
            self._rate_limits += 1
            if self._rate_limits >= MAX_RATE_LIMITS:
                self.should_stop = True

    async def _store(self, response: Response, depth: int, source_type: str,
                     requested: str = "") -> None:
        url = clean_url(response.url)
        key = page_key(url)
        # Decided by the final address, so a redirect cannot upgrade a source.
        if URL(url).host in self.user_hosts:
            source_type = "user_provided"
        # A page that sends visitors to a sign-in screen is not company content.
        if (skip_reason(url) == "account_or_cart_page"
                and skip_reason(requested or url) != "account_or_cart_page"):
            raise FetchError("login_required", f"redirected to {url}")
        data = page_data_from_html(response.body, url)
        content = extract_content(response.body)
        if NOT_FOUND.search(content["title"]) or NOT_FOUND.search(data["heading"] or ""):
            raise FetchError("not_found_page", "the page says it was not found")
        placeholders = content.pop("placeholders")
        digest = hashlib.sha256(content["text"].encode()).hexdigest()
        path = key.split("?", 1)[0]
        near_copy = "?" in key and any(
            p.key.split("?", 1)[0] == path and same_content(p.text, content["text"])
            for p in self.result.pages)
        if key in self.page_data or near_copy or (content["text"] and digest in self._hashes):
            self.result.skipped["duplicate_page"] += 1
        elif len(self.page_data) < self.max_pages:
            self.visited.add(key)
            self._hashes.add(digest)
            self._placeholder_pages += bool(placeholders)
            self.page_data[key] = data
            self.result.pages.append(PageRecord(
                url=url, key=key, page_type=classify_page(url)[0], depth=depth,
                source_type=source_type, accessed_at=utc_now(),
                heading=data["heading"], first_paragraph=data["first_paragraph"],
                outgoing_links=data["outgoing_links"], image_urls=data["image_urls"],
                content_hash=digest, **content,
            ))
        anchors = link_texts(response.body, url)
        for link in data["outgoing_links"]:
            await self._enqueue(link, depth + 1, "company_website",
                                anchor=anchors.get(link, ""))

    async def _visit(self, url: str, depth: int, source_type: str) -> None:
        try:
            response = await self._request(url, scope=self.allowed_hosts, robots=True)
            await self._store(response, depth, source_type, url)
        except FetchError as error:
            self._fail(url, error)
        except Exception as error:   # one bad page must not end the crawl
            self.result.failures.append(Failure(url, "processing_error", repr(error)))

    async def _start(self) -> bool:
        """Fetch the start page first so redirects decide which host to crawl."""
        try:
            response = await self._request(self.base_url, scope=None, robots=True)
        except FetchError as error:
            self._fail(self.base_url, error)
            return False

        host = URL(response.url).host
        entered = URL(self.base_url).host
        self.base_domain = host
        self.allowed_hosts = host_variants(host)
        self.result.resolved_url = response.url
        self.result.domain = host.removeprefix("www.")
        if host not in host_variants(entered):
            self.result.warnings.append(
                f"The start address redirected from {entered} to {host}. "
                "Check that this is the company you meant."
            )

        for extra in self.extra_urls:
            extra = extra if "://" in extra else f"https://{extra}"
            try:
                extra_host = validate_url(extra, self.policy).host
            except FetchError as error:
                self._fail(extra, error)
                continue
            if extra_host not in self.allowed_hosts:
                self.user_hosts |= host_variants(extra_host)
                self.allowed_hosts |= host_variants(extra_host)
            await self._enqueue(extra, 0, "user_provided", seed=True)

        await self.add_page_visit(page_key(self.base_url))
        await self.add_page_visit(page_key(response.url))
        try:
            await self._store(response, 0, "company_website", self.base_url)
        except FetchError as error:
            self._fail(self.base_url, error)
            return False
        return True

    async def _discover_sitemaps(self) -> None:
        """Find important pages that no collected link points to. Sitemaps are
        fetched with the same address, scope and robots.txt rules as pages."""
        start = URL(self.result.resolved_url)
        try:
            rules = await self._robots_for(start)
        except FetchError:
            return
        waiting = [*rules.sitemaps[:2], str(start.origin().with_path("/sitemap.xml"))]
        seen: set[str] = set()
        found: list[str] = []
        while waiting and len(seen) < MAX_SITEMAPS:
            address = waiting.pop(0)
            if address in seen or address.endswith(".gz"):
                continue
            seen.add(address)
            try:
                reply = await self._request(
                    address, scope=self.allowed_hosts, robots=True, html_only=False)
            except FetchError:
                continue   # a missing sitemap is normal, not a failed page
            locations = sitemap_locations(reply.body)
            if "<sitemapindex" in reply.body[:2000].lower():
                waiting += locations[:MAX_SITEMAPS]
            else:
                found += locations
        per_type: Counter = Counter()
        added = 0
        # Short addresses first: "/about" before "/products/item-9213".
        for address in sorted(dict.fromkeys(found), key=lambda u: (u.count("/"), len(u))):
            page_type = classify_page(address)[0]
            if (page_type not in SITEMAP_TYPES or added >= MAX_SITEMAP_LINKS
                    or per_type[page_type] >= MAX_SITEMAP_PER_TYPE):
                continue
            before = len(self._queue)
            await self._enqueue(address, 1, "company_website")
            if len(self._queue) > before:
                per_type[page_type] += 1
                added += 1

    async def _drain(self) -> None:
        running: set[asyncio.Task] = set()
        attempts = 1
        try:
            while True:
                while (
                    self._queue
                    and not self.should_stop
                    and len(running) < self.max_concurrency
                    and len(self.page_data) + len(running) < self.max_pages
                    and attempts < self.max_pages * 3
                ):
                    _, depth, _, url, source_type = heapq.heappop(self._queue)
                    running.add(asyncio.create_task(self._visit(url, depth, source_type)))
                    attempts += 1
                if not running:
                    return
                done, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
        finally:
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)

    def _finish(self, timed_out: bool) -> CrawlResult:
        result = self.result
        if timed_out:
            result.warnings.append(f"Stopped after the {self.max_seconds:g}s time limit.")
        if self._rate_limits >= MAX_RATE_LIMITS:
            result.warnings.append("Stopped early because the site asked us to slow down (HTTP 429).")
        blocked = sum(1 for f in result.failures if f.status in (401, 403, 429, 503))
        if blocked:
            result.warnings.append(
                f"{blocked} request(s) were refused or unavailable. "
                "The site may block automated visitors; BizLens does not bypass this."
            )
        walls = sum(1 for f in result.failures if f.reason == "login_required")
        if walls:
            result.warnings.append(
                f"{walls} page(s) asked visitors to sign in. BizLens does not log in, "
                "so that content is missing from this research.")
        gone = sum(1 for f in result.failures if f.reason == "not_found_page")
        if gone:
            result.warnings.append(
                f"{gone} page(s) said they were not found although the site answered "
                "normally. They were not saved.")
        if self._placeholder_pages:
            result.warnings.append(
                f"{self._placeholder_pages} page(s) showed loading placeholders. Content "
                "that needs JavaScript is missing from this research.")
        thin = sum(1 for p in result.pages if len(p.text) < THIN_TEXT_CHARS)
        if result.pages and thin * 2 >= len(result.pages):
            result.warnings.append(
                f"{thin} of {len(result.pages)} page(s) had very little text. "
                "The site may need JavaScript, which BizLens does not run."
            )
        if result.pages:
            partial = timed_out or self.should_stop
            result.status = "partial" if partial else "completed"
        result.finished_at = utc_now()
        return result

    async def crawl(self):
        """Return page data keyed like the original; details are in `result`."""
        timed_out = False
        try:
            async with asyncio.timeout(self.max_seconds):
                if await self._start():
                    if self.max_pages > 1:
                        await self._discover_sitemaps()
                    await self._drain()
        except TimeoutError:
            timed_out = True
        finally:
            pending = [t for t in self._robots.values() if not t.done()]
            for task in pending:
                task.cancel()
            await asyncio.gather(*self._robots.values(), return_exceptions=True)
        self._finish(timed_out)
        return self.page_data


async def collect(url: str, **options) -> CrawlResult:
    async with SafeCrawler(url, **options) as crawler:
        await crawler.crawl()
        return crawler.result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bizlens.collector",
        description="Safely collect a company website into SQLite.",
    )
    parser.add_argument("url")
    parser.add_argument("--max-pages", type=int, default=20, help="1-100 (default 20)")
    parser.add_argument("--concurrency", type=int, default=3, help="1-5 (default 3)")
    parser.add_argument("--delay", type=float, default=0.5,
                        help="seconds between requests, minimum 0.2 (default 0.5)")
    parser.add_argument("--extra", action="append", default=[], metavar="URL",
                        help="another official page, e.g. an investor site (repeatable)")
    parser.add_argument("--db", default=str(db.DEFAULT_DB))
    args = parser.parse_args(argv)

    result = asyncio.run(collect(
        args.url,
        max_pages=args.max_pages,
        max_concurrency=args.concurrency,
        delay=max(0.2, args.delay),
        extra_urls=args.extra,
    ))

    print(f"Status: {result.status}")
    print(f"Pages saved: {len(result.pages)}")
    for page_type, count in sorted(Counter(p.page_type for p in result.pages).items()):
        print(f"  {page_type}: {count}")
    if result.failures:
        print(f"Failed requests: {len(result.failures)}")
        for failure in result.failures[:5]:
            print(f"  {failure.reason}: {failure.url} {failure.detail}")
    for warning in result.warnings:
        print(f"Warning: {warning}")
    if not result.pages:
        print("Nothing was saved.")
        return 1

    connection = db.connect(args.db)
    try:
        run_id = db.save_crawl(connection, result)
    finally:
        connection.close()
    print(f"Saved as crawl run {run_id} in {args.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
