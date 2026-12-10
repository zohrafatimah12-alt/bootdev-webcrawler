"""Background website collections and analyses, one at a time.

Progress lives in memory. Results and analysis history are saved in SQLite.
"""

import asyncio
import itertools
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from bizlens import db
from bizlens.analysis import service
from bizlens.analysis.provider import ProviderError, QuotaExceededError
from bizlens.collector import SafeCrawler

MAX_KEPT = 20
MIN_DELAY = 0.5
HOUR = 3600
# Job starts allowed per hour: protects websites and the free Gemini quota.
LIMITS = {"collect": 30, "analysis": 10}
log = logging.getLogger("bizlens.jobs")

REASONS = {
    "http_error": "The website refused or could not serve the page",
    "blocked_by_robots": "The website's robots.txt does not allow this page",
    "robots_unavailable": "robots.txt could not be read, so BizLens did not crawl",
    "blocked_address": "That address is private or internal and is not allowed",
    "blocked_port": "Only standard web ports are allowed",
    "invalid_url": "That is not a supported web address",
    "network_error": "The website could not be reached",
    "timeout": "The website took too long to respond",
    "not_html": "The address is not a web page",
    "too_large": "The page is too large",
    "too_many_redirects": "The website redirected too many times",
    "off_site_redirect": "A page redirected to a different website",
    "unsupported_encoding": "The page uses a compression BizLens does not support",
    "bad_encoding": "The page's compressed content is damaged",
    "login_required": "The page asks visitors to sign in; BizLens does not log in",
    "not_found_page": "The page says it was not found",
}


@dataclass
class Job:
    id: int
    kind: str                     # "collect" or "analysis"
    title: str
    status: str = "running"       # running | done | failed
    attempt_id: int | None = None
    cancel_requested: bool = False
    message: str = "Starting"
    result_url: str = ""
    max_pages: int = 0
    db_path: str = ""              # the database this job writes to
    workspace: str = ""            # public mode: the visitor workspace that owns it
    crawler: SafeCrawler | None = field(default=None, repr=False)
    task: asyncio.Task | None = field(default=None, repr=False)

    def snapshot(self) -> dict:
        result = self.crawler.result if self.crawler else None
        return {
            "id": self.id, "kind": self.kind, "title": self.title,
            "status": self.status, "message": self.message,
            "result_url": self.result_url, "max_pages": self.max_pages,
            "pages": len(result.pages) if result else 0,
            "recent_pages": [p.url for p in result.pages[-5:]] if result else [],
            "failures": [
                {"url": f.url, "reason": REASONS.get(f.reason, f.reason),
                 "detail": f"HTTP {f.status}" if f.status else ""}
                for f in result.failures[-8:]] if result else [],
            "warnings": list(result.warnings) if result else [],
        }


class JobBusy(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_start(db_path, url: str) -> int:
    parts = urlsplit(url if "://" in url else f"https://{url}")
    connection = db.connect(db_path)
    try:
        with connection:
            return connection.execute(
                "INSERT INTO collection_attempts (requested_url, domain, status, started_at) "
                "VALUES (?, ?, 'running', ?)",
                (url, (parts.hostname or "").removeprefix("www."), _now())).lastrowid
    finally:
        connection.close()


def record_end(db_path, attempt_id: int, status: str, message: str,
               run_id: int | None = None, domain: str | None = None) -> None:
    connection = db.connect(db_path)
    try:
        with connection:
            connection.execute(
                "UPDATE collection_attempts SET status = ?, message = ?, finished_at = ?, "
                "crawl_run_id = ?, domain = COALESCE(?, domain) WHERE id = ?",
                (status, message[:500], _now(), run_id, domain, attempt_id))
    finally:
        connection.close()


def mark_interrupted(db_path) -> int:
    """Called at startup: anything still "running" died with an earlier server."""
    connection = db.connect(db_path)
    try:
        with connection:
            return connection.execute(
                "UPDATE collection_attempts SET status = 'interrupted', finished_at = ?, "
                "message = 'The server stopped before this collection finished. Nothing "
                "from it was saved.' WHERE status = 'running'", (_now(),)).rowcount
    finally:
        connection.close()


class JobManager:
    def __init__(self, db_path, provider_factory, collector_options: dict | None = None):
        self.db_path = db_path
        self.provider_factory = provider_factory
        self.collector_options = collector_options or {}   # tests only
        self.jobs: dict[int, Job] = {}
        self._ids = itertools.count(1)
        self._starts: dict[str, list[float]] = {kind: [] for kind in LIMITS}
        self.limits: dict[str, int] = {}   # overrides of LIMITS (public mode)
        self.on_change = None          # called with the job after it ends (saving copies)
        self.on_quota = None           # called when Gemini reports its quota is used up

    @property
    def active(self) -> Job | None:
        return next((j for j in self.jobs.values() if j.status == "running"), None)

    def _start(self, kind: str, title: str, work, db_path=None, workspace: str = "") -> Job:
        if self.active:
            raise JobBusy(f"Wait for the current job to finish: {self.active.title}")
        now = time.monotonic()
        recent = [t for t in self._starts[kind] if now - t < HOUR]
        limit = self.limits.get(kind, LIMITS[kind])
        if len(recent) >= limit:
            raise JobBusy(f"Hourly limit reached ({limit} {kind} jobs). "
                          "Try again later.")
        self._starts[kind] = [*recent, now]
        job = Job(next(self._ids), kind, title, db_path=str(db_path or self.db_path),
                  workspace=workspace)
        self.jobs[job.id] = job
        while len(self.jobs) > MAX_KEPT:
            del self.jobs[next(iter(self.jobs))]
        job.task = asyncio.create_task(self._guard(job, work))
        return job

    def _record_failure(self, job: Job, status: str = "failed") -> None:
        if job.attempt_id is None:
            return
        try:
            record_end(job.db_path, job.attempt_id, status, job.message)
        except Exception as error:   # the job result still reaches the user
            log.error("could not record job %s: %s", job.id, type(error).__name__)

    async def _guard(self, job: Job, work) -> None:
        try:
            await self._attempt(job, work)
        finally:
            if self.on_change:
                self.on_change(job)

    async def _attempt(self, job: Job, work) -> None:
        try:
            await work(job)
        except asyncio.CancelledError:
            job.status = "failed"
            job.message = ("Cancelled. Nothing from this collection was saved."
                           if job.cancel_requested
                           else "Stopped because the server shut down.")
            self._record_failure(job, "cancelled" if job.cancel_requested else "interrupted")
            if not job.cancel_requested:
                raise
            return
        except ProviderError as error:
            job.status, job.message = "failed", str(error)
            if isinstance(error, QuotaExceededError) and self.on_quota:
                self.on_quota()
        except Exception as error:   # never leave a job spinning
            # Only the type is logged: messages could contain request details.
            log.error("job %s failed: %s", job.id, type(error).__name__)
            job.status = "failed"
            job.message = f"Unexpected error ({type(error).__name__}). Nothing else was changed."
        if job.status == "failed":
            self._record_failure(job)

    def cancel(self, job: Job) -> bool:
        """Only collections can be cancelled: a sent AI request cannot be unsent."""
        if job.kind != "collect" or job.status != "running" or job.task is None:
            return False
        job.cancel_requested = True
        job.task.cancel()
        return True

    def collect(self, url: str, max_pages: int, extra_urls: list[str], db_path=None,
                workspace: str = "") -> Job:
        async def work(job: Job) -> None:
            job.attempt_id = record_start(job.db_path, url)
            options = {"delay": MIN_DELAY, **self.collector_options}
            async with SafeCrawler(url, max_pages=max_pages, extra_urls=extra_urls,
                                   **options) as crawler:
                job.crawler, job.max_pages = crawler, crawler.max_pages
                job.message = "Collecting public pages"
                await crawler.crawl()
            result = crawler.result
            if not result.pages:
                first = result.failures[0] if result.failures else None
                reason = REASONS.get(first.reason, first.reason) if first else "No pages found"
                detail = f" (HTTP {first.status})" if first and first.status else ""
                job.status = "failed"
                job.message = (f"{reason}{detail}. Nothing was saved. "
                               "BizLens does not bypass website protections.")
                return
            connection = db.connect(job.db_path)
            try:
                run_id = db.save_crawl(connection, result)
            finally:
                connection.close()
            record_end(job.db_path, job.attempt_id, "saved",
                       f"{len(result.pages)} page(s) saved", run_id, result.domain)
            job.result_url = f"/c/{quote(result.domain)}/overview?run={run_id}"
            job.status = "done"
            job.message = (f"Saved {len(result.pages)} page(s). No AI analysis has run; "
                           "start it from the company page when you choose.")
        return self._start("collect", f"Collecting {url}", work, db_path, workspace)

    def analyze(self, domain: str, run_id: int, step: str, db_path=None,
                workspace: str = "") -> Job:
        path = str(db_path or self.db_path)

        def blocking() -> None:
            connection = db.connect(path)
            try:
                provider = self.provider_factory()
                if step == "profile":
                    service.analyze_run(connection, run_id, provider)
                else:
                    service.analyze_reasoned(connection, run_id, step, provider)
            finally:
                connection.close()

        async def work(job: Job) -> None:
            job.message = "One request sent to Gemini. Waiting for the answer."
            await asyncio.to_thread(blocking)
            section = {"profile": "overview"}.get(step, step)
            job.result_url = f"/c/{quote(domain)}/{section}?run={run_id}"
            job.status, job.message = "done", "Analysis saved after the evidence checks."
        return self._start("analysis", f"Analyzing {domain} ({step})", work, db_path,
                           workspace)

    async def close(self) -> None:
        tasks = [j.task for j in self.jobs.values() if j.task and not j.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
